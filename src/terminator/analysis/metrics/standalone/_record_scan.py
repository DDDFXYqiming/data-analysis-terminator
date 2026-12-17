from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class RecordCollector:
    consume: Callable[[list[dict]], None]
    finish: Callable[[], dict]


_PAGE_SIZE = 10000


def _body(context: dict[str, Any], source: list[str]) -> dict[str, Any]:
    return {
        "size": _PAGE_SIZE,
        "track_total_hits": True,
        "query": dict(context.get("query") or {"match_all": {}}),
        "_source": list(source),
    }


def scan_query(context: dict[str, Any], source: list[str]) -> dict[str, Any]:
    return {**_body(context, source), "__scroll__": True}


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
