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


def validate_replacements(render: dict, candidates: dict, *, proposed: dict | None = None) -> None:
    """Batch imports may replace only columns of an independent existing sheet."""
    from collections import Counter

    from terminator.render.xlsx_ledger import configured_route_names
    from terminator.render.ledger_reconciliation import bound_sheet_ids

    def name(value):
        return value.strip()[:31].casefold() if isinstance(value, str) else ""

    def sheets(ledger):
        rows = ledger.get("sheets") if isinstance(ledger, dict) else None
        return [row for row in rows if isinstance(row, dict)] if isinstance(rows, list) else []

    def body_links(node):
        if isinstance(node, dict):
            yield name(node.get("verify_with_ledger"))
            if node.get("ledger_only") or node.get("cross_ledger"):
                yield name(node.get("ledger_sheet"))
            for child in node.values():
                yield from body_links(child)
        elif isinstance(node, list):
            for child in node:
                yield from body_links(child)

    saved = render.get("ledgers") or {}
    replaced = candidates.keys() & saved.keys()
    if not replaced:
        return
    protected = configured_route_names(render) | set(body_links(render.get("content_templates")))
    referenced_ids = bound_sheet_ids(saved) | bound_sheet_ids(proposed if proposed is not None else candidates)
    names = Counter(name(sheet.get("sheet_name") or sheet.get("title") or key)
                    for key, ledger in saved.items() for sheet in sheets(ledger))
    for ledger in (*saved.values(), *(proposed if proposed is not None else candidates).values()):
        for sheet in sheets(ledger):
            compose = sheet.get("compose")
            if isinstance(compose, dict) and isinstance(compose.get("sources"), list):
                protected.update(name(source) for source in compose["sources"])

    for key in replaced:
        prev, next_ = saved[key], candidates[key]
        previous, following = sheets(prev), sheets(next_)
        if len(previous) != 1 or len(following) != 1 or len(prev["sheets"]) != 1 or len(next_["sheets"]) != 1:
            raise HTTPException(409, "批量表头替换只支持身份明确的单工作表台账")
        old, new = previous[0], following[0]
        display = old.get("sheet_name")
        if (not isinstance(display, str) or not display.strip() or names[name(display)] != 1
                or name(display) in protected or old.get("reconciliation")
                or old.get("reconciliation_id") in referenced_ids
                or any(option in old for option in ("compose", "nested", "group_by", "table_display"))):
            raise HTTPException(409, f"「{display or key}」被正文、合并或勾稽使用，或不是身份明确的普通表；本批不写入")
        if ({k: v for k, v in prev.items() if k != "sheets"} != {k: v for k, v in next_.items() if k != "sheets"}
                or {k: v for k, v in old.items() if k != "columns"} != {k: v for k, v in new.items() if k != "columns"}):
            raise HTTPException(409, f"「{display}」只允许替换列；原工作表、来源和取数范围必须不变")
