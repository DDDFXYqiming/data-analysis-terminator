"""Short-lived progress for one explicit canvas request, not the formal report job index."""

from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from threading import Lock
from time import monotonic

from anyio import from_thread
from fastapi import Request

from terminator.progress import ProgressCallback, PreviewCancelled


@dataclass(frozen=True)
class Progress:
    stage: str = "profile"
    done: int = 0
    total: int = 0
    message: str = "正在读取方案与数据范围"


@dataclass
class Active:
    started: float
    progress: Progress
    trial: bool = False
    cancelled: bool = False


_lock = Lock()
_active: dict[tuple[Path, str], Active] = {}


@contextmanager
def observe(profile: Path, key: str | None, *, trial: bool = False, request: Request | None = None) -> Iterator[ProgressCallback | None]:
    if key is None:
        yield None
        return
    scope = (profile.resolve(), key)
    entry = Active(monotonic(), Progress(), trial)
    with _lock:
        if scope in _active:
            raise PreviewCancelled("进度标识正在使用")
        _active[scope] = entry

    checked = entry.started

    def update(stage: str, done: int, total: int, message: str) -> None:
        nonlocal checked
        now = monotonic()
        if request is not None and now - checked >= 0.5:
            checked = now
            if from_thread.run(request.is_disconnected):
                raise PreviewCancelled("预览连接已断开")
        with _lock:
            if entry.cancelled:
                raise PreviewCancelled("已取消本次预览")
            entry.progress = Progress(stage, done, total, message)

    try:
        yield update
        if trial and entry.cancelled:
            raise PreviewCancelled("已取消本次预览")
    finally:
        with _lock:
            _active.pop(scope, None)


def read(profile: Path, key: str) -> dict[str, str | int] | None:
    scope = (profile.resolve(), key)
    with _lock:
        entry = _active.get(scope)
        if entry is None:
            return None
        event = entry.progress
        return {
            "stage": event.stage, "done": event.done, "total": event.total, "message": event.message,
            "elapsedSeconds": int(monotonic() - entry.started),
        }


def cancel(profile: Path, key: str, *, trial: bool) -> bool:
    scope = (profile.resolve(), key)
    with _lock:
        entry = _active.get(scope)
        if entry is None or entry.trial != trial:
            return False
        entry.cancelled = True
        return True
