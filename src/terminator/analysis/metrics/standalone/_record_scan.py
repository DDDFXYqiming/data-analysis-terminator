from __future__ import annotations

from abc import ABC, abstractmethod
from collections import Counter, deque
from collections.abc import Callable, Iterable, Iterator
from dataclasses import dataclass
from datetime import timedelta
from itertools import chain
from typing import Any

from terminator.config.schema import MetricDefinition
from terminator.logger import get_logger

@dataclass(frozen=True)
class SharedPage:
    key: tuple[str, ...]
    prepare: Callable[[list[dict]], Any]
    consume: Callable[[list[dict], Any], None]


@dataclass(frozen=True)
class RecordCollector:
    consume: Callable[[list[dict]], None]
    finish: Callable[[], dict]
    close: Callable[[], None] | None = None
    shared_page: SharedPage | None = None

    def __enter__(self):
        return self

    def __exit__(self, kind, *_):
        if self.close is None:
            return
        try:
            self.close()
        except Exception as exc:
            if kind is None:
                raise
            get_logger().warning("指标临时资源清理失败：%s", type(exc).__name__)


_PAGE_SIZE = 10000


def scan_query(context: dict[str, Any], source: list[str]) -> dict[str, Any]:
    return {
        "__scroll__": True,
        "size": _PAGE_SIZE,
        "track_total_hits": True,
        "query": dict(context.get("query") or {"match_all": {}}),
        "_source": list(source),
    }


def chronological_query(query: dict, source: list[str], field: str, page_size: int) -> dict[str, Any]:
    if page_size < 1:
        raise ValueError("fetch_size 必须大于 0")
    return {
        "__scroll__": True,
        "size": min(page_size, _PAGE_SIZE),
        "query": query,
        "sort": [{field: {"order": "asc"}}],
        "_source": source,
    }


class ChronologicalMetric(ABC):
    def normalize(self, definition: MetricDefinition, response: dict, context: dict) -> dict:
        return self.normalize_hits(definition, response.get("hits", {}).get("hits", []), context)

    def normalize_pages(self, definition: MetricDefinition, pages: Iterable[list[dict]], context: dict) -> dict:
        return self.normalize_hits(definition, chain.from_iterable(pages), context)

    @abstractmethod
    def normalize_hits(self, definition: MetricDefinition, hits: Iterable[dict], context: dict) -> dict:
        ...


def window_counts(records: Iterable[dict], minutes: int, *, by_label: bool = True) -> Iterator[tuple[dict, int]]:
    duration = timedelta(minutes=minutes)
    counts = Counter()
    active = deque()
    for record in records:
        key = record["label"] if by_label else None
        counts[key] += 1
        active.append((record["dt"], key))
        start = record["dt"] - duration
        while active and active[0][0] < start:
            _, expired = active.popleft()
            counts[expired] -= 1
            if not counts[expired]:
                del counts[expired]
        yield record, counts[key]


def labels(context: dict[str, Any]) -> dict[str, Any]:
    return dict((context.get("data_profile") or {}).get("labels") or {})


def label_items(context: dict[str, Any], name: str) -> list[str]:
    value = labels(context).get(name) or []
    return [str(item) for item in value] if isinstance(value, (list, tuple)) else []


def label_text(context: dict[str, Any], name: str, default: str = "") -> str:
    value = labels(context).get(name)
    return str(value) if value else default


def label_map(context: dict[str, Any], name: str) -> dict[str, Any]:
    value = labels(context).get(name) or {}
    return dict(value) if isinstance(value, dict) else {}


def province_names(context: dict[str, Any]) -> list[str]:
    mapping = (context.get("data_profile") or {}).get("province_names") or {}
    return sorted(str(value) for value in mapping.values())
