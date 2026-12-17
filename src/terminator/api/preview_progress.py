"""Short-lived progress for one explicit canvas request, not the formal report job index."""

from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from threading import Lock
from time import monotonic

from terminator.progress import ProgressCallback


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


_lock = Lock()
_active: dict[tuple[Path, str], Active] = {}


@contextmanager
def observe(profile: Path, key: str | None) -> Iterator[ProgressCallback | None]:
    if key is None:
        yield None
        return
    scope = (profile.resolve(), key)
    entry = Active(monotonic(), Progress())
    with _lock:
        _active[scope] = entry

    def update(stage: str, done: int, total: int, message: str) -> None:
        with _lock:
            entry.progress = Progress(stage, done, total, message)

    try:
        yield update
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
