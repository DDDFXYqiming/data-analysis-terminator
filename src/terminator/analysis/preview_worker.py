from __future__ import annotations

import logging
import multiprocessing
import os
import sys
import threading
from concurrent.futures import ProcessPoolExecutor
from concurrent.futures.process import BrokenProcessPool
from contextlib import asynccontextmanager

from terminator.analysis.metrics._query_plan import build_metric_definitions, order_metric_dependencies
from terminator.analysis.metrics._registry import get_metric_modules
from terminator.logger import DATE_FORMAT, LOG_FORMAT, get_logger
from terminator.progress import PreviewCancelled, emit


def _watch_parent(parent):
    parent.join()
    os._exit(0)


_CHANNEL = None


def _warm(channel):
    from terminator.agent_core import TerminatorAgent

    global _CHANNEL
    _CHANNEL = channel

    parent = multiprocessing.parent_process()
    if parent is not None:
        threading.Thread(target=_watch_parent, args=(parent,), daemon=True).start()
    logger = get_logger()
    if not logger.handlers:
        handler = logging.StreamHandler()
        handler.setFormatter(logging.Formatter(LOG_FORMAT, DATE_FORMAT))
        logger.addHandler(handler)
        logger.setLevel(logging.INFO)
    get_metric_modules()
    return TerminatorAgent.__name__


def _ready():
    return _CHANNEL is not None


def _run(path, settings, snapshot):
    from terminator.agent_core import TerminatorAgent
    from terminator.config.profile import clear_profile_caches

    def forward(*event):
        _CHANNEL.send(event)
        if not _CHANNEL.recv():
            raise PreviewCancelled("已取消本次预览")

    clear_profile_caches(keep_preview_results=True)
    agent = TerminatorAgent(settings)
    agent.snapshot = snapshot
    try:
        data = agent.analyze(profile_path=path, skip_llm=True, on_progress=forward)
        return data.metric_results
    finally:
        if "es" in vars(agent):
            agent.es.close()


class PreviewWorker:
    def __init__(self):
        self._pool = None
        self._channel = None
        self._slot = threading.Lock()
        self._ctx = multiprocessing.get_context("spawn")

    def prepare(self, cfg, required):
        if multiprocessing.current_process().daemon or getattr(sys, "frozen", False):
            return False
        modules = get_metric_modules()
        try:
            definitions = build_metric_definitions((cfg.get("metrics") or {}).get("metrics") or [])
            order = order_metric_dependencies(required, definitions)
        except (KeyError, TypeError, ValueError):
            return False
        if not any(hasattr(modules.get(definitions[mid].module), "record_collector") for mid in order):
            return False
        if self._slot.acquire(blocking=False):
            try:
                if self._pool is None:
                    # Share the progress pipe at spawn, not by transferring a new descriptor
                    # for each request through the executor's queue.
                    self._channel, child = self._ctx.Pipe()
                    with child:
                        self._pool = ProcessPoolExecutor(max_workers=1, mp_context=self._ctx,
                                                         initializer=_warm, initargs=(child,))
                        self._pool.submit(_ready)
            except (OSError, RuntimeError):
                self.close()
                get_logger().warning("无法准备独立分析进程，本次使用原取数路径")
                return False
            finally:
                self._slot.release()
        return self._pool is not None

    def analyze(self, path, settings, snapshot, progress):
        while not self._slot.acquire(timeout=0.5):
            emit(progress, "profile", 0, 0, "正在等待明细分析")
        try:
            if self._pool is None or self._channel is None:
                raise RuntimeError("明细分析进程已停止，请重新取数")
            parent = self._channel
            future = self._pool.submit(_run, path, settings, snapshot)
            while not future.done():
                if parent.poll(0.1):
                    event = parent.recv()
                    try:
                        emit(progress, *event)
                    except BaseException:
                        parent.send(False)
                        # The single slot owns this pipe until the cancelled future has exited.
                        # A following request must not receive or acknowledge its event.
                        try:
                            future.result()
                        except PreviewCancelled:
                            pass
                        except Exception:
                            self.close()
                        raise
                    parent.send(True)
            return future.result()
        except (BrokenProcessPool, EOFError, OSError) as exc:
            self.close()
            raise RuntimeError("明细分析进程提前退出，请重新取数") from exc
        finally:
            self._slot.release()

    def close(self):
        pool, channel = self._pool, self._channel
        self._pool = self._channel = None
        if channel is not None:
            channel.close()
        if pool is not None:
            pool.shutdown(cancel_futures=True)


@asynccontextmanager
async def preview_lifespan(app):
    worker = PreviewWorker()
    app.state.preview_worker = worker
    try:
        yield
    finally:
        app.state.preview_worker = None
        worker.close()
