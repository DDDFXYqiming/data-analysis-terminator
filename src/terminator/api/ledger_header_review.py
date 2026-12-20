"""Server-side, short-lived proof for one exact batch of reviewed worksheets."""
from dataclasses import dataclass
from pathlib import Path
from threading import Lock
from time import monotonic
from uuid import uuid4

from fastapi import HTTPException

from terminator.api.operations import digest


@dataclass(frozen=True)
class Review:
    target: Path
    basis: str
    candidates: str
    expires: float


class HeaderReviews:
    def __init__(self):
        self._lock = Lock()
        self._items: dict[str, Review] = {}

    def issue(self, target: Path, basis: str, config: dict) -> str:
        token = uuid4().hex
        review = Review(target.resolve(), basis, digest(list(config.items())), monotonic() + 1800)
        with self._lock:
            while len(self._items) >= 128:
                self._items.pop(next(iter(self._items)))
            self._items[token] = review
        return token

    def check(self, target: Path, basis: str | None, config: dict, token: str) -> None:
        with self._lock:
            review = self._items.get(token)
        if (not review or review.expires <= monotonic() or review.target != target.resolve()
                or not basis or basis != review.basis or digest(list(config.items())) != review.candidates):
            raise HTTPException(409, "批建预检已过期，或已确认的工作表、方案和数据有变化；请重新核对待保存的批建表")
