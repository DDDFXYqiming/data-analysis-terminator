"""Durable per-file job state. The manifest excludes the immutable rendering recipe."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
import json
import os
from pathlib import Path
from tempfile import NamedTemporaryFile
from threading import BoundedSemaphore, Lock


_publication = Lock()


class Busy(RuntimeError):
    pass


def read_batch(path: Path):
    with _publication:
        if not path.is_file() or path.resolve() != path.absolute():
            raise FileNotFoundError(path)
        contents = path.read_bytes()
    return json.loads(contents)


def dump(path: Path, payload):
    with NamedTemporaryFile(dir=path.parent, prefix=".dat-", delete=False, mode="w",encoding="utf-8") as tmp:
        shadow=Path(tmp.name)
        try:
            tmp.write(json.dumps(payload,ensure_ascii=False,default=str,separators=(",",":")))
            tmp.flush()
            os.fsync(tmp.fileno())
        except BaseException:
            tmp.close()
            shadow.unlink(missing_ok=True)
            raise
    try:
        with _publication:
            os.replace(shadow,path)
    finally:
        shadow.unlink(missing_ok=True)


@contextmanager
def lease(folder: Path):
    """Nonblocking per-batch advisory lock; the OS frees it on process death."""
    lock=folder/".worker.lock"
    if lock.is_symlink():
        raise OSError("batch lock cannot be a link")
    with lock.open("a+b",buffering=0) as fd:
        if os.name=="nt":
            import msvcrt
            if fd.seek(0,os.SEEK_END)==0:
                fd.write(b"0")
            fd.seek(0)
            try:
                msvcrt.locking(fd.fileno(),msvcrt.LK_NBLCK,1)
            except OSError as exc:
                raise Busy from exc
            try:
                yield
            finally:
                fd.seek(0)
                msvcrt.locking(fd.fileno(),msvcrt.LK_UNLCK,1)
        else:
            import fcntl
            try:
                fcntl.flock(fd.fileno(),fcntl.LOCK_EX|fcntl.LOCK_NB)
            except BlockingIOError as exc:
                raise Busy from exc
            try:
                yield
            finally:
                fcntl.flock(fd.fileno(),fcntl.LOCK_UN)


class Runner:
    def __init__(self,max_pending=4):
        self.pending=BoundedSemaphore(max_pending)
        self.executor=ThreadPoolExecutor(max_workers=min(2,max_pending),thread_name_prefix="dat-batch")

    def submit_locked(self,lock,work):
        """The caller owns the lock; transfer it to the bounded worker on success."""
        if not self.pending.acquire(blocking=False):
            raise Busy("batch queue is full")
        try:
            self.executor.submit(self._run,lock,work)
        except BaseException:
            self.pending.release()
            raise

    def _run(self,lock,work):
        try:
            work()
        finally:
            try:
                lock.__exit__(None,None,None)
            finally:
                self.pending.release()


def row_status(row):
    states={item["status"] for item in row["formats"]}
    if "running" in states:
        return "running"
    if "queued" in states:
        return "queued"
    if "done" in states:
        return "done" if states=={"done"} else "partial"
    if "revoked" in states:
        return "revoked"
    return "failed"


def reconcile(manifest):
    for row in manifest["entries"]:
        row["status"]=row_status(row)
        row["failed"]=[{"format":slot["format"],"reason":slot["reason"]}
                       for slot in row["formats"] if slot["status"] in {"failed","revoked"}]
        if row["failed"]:
            row["reason"]="有格式未交付；查看具体原因"
        else:
            row.pop("reason",None)
    manifest["phase"]="running" if any(r["status"] in {"queued","running"} for r in manifest["entries"]) else "settled"
    return manifest
