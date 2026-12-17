"""Rehearse historical order definitions from bounded, user-selected local evidence."""

from __future__ import annotations

import hashlib
import re
from collections.abc import Callable
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, Field

from terminator.report_materials import inspect_material
from terminator.report_period_facts import PeriodFacts

Model = Literal["orders", "rows"]
# Bump whenever the underlying saved period result or calculation semantics change.
TRIAL_REUSE_VERSION = 1
ALIASES = {
    "order": {"订单号", "订单编号", "订单id", "order_id", "order_no"},
    "status": {"取消状态", "订单状态", "状态", "status", "order_status"},
    "complaint": {"是否投诉", "投诉标记", "投诉状态", "complaint", "complained"},
}


class TrialColumns(BaseModel):
    order: str = Field(min_length=1, max_length=256)
    status: str = Field(min_length=1, max_length=256)
    complaint: str = Field(min_length=1, max_length=256)


class TrialFields(TrialColumns):
    cancelled: str = Field(min_length=1, max_length=80)
    flagged: str = Field(min_length=1, max_length=80)


class TrialInput(TrialFields):
    revision: int = Field(ge=0)
    period_columns: dict[str, TrialColumns] = Field(default_factory=dict, max_length=12)


class TrialDecision(BaseModel):
    revision: int = Field(ge=0)
    model: Literal["orders", "rows", "skip", "pending"]


class TrialMeasure(BaseModel):
    numerator: int
    denominator: int
    rate: str
    mom: str = ""
    yoy: str = ""
    matches_source: bool | None = None


class TrialPeriod(BaseModel):
    month: str
    source: str = ""
    source_rate: str = ""
    tables: list[str] = []
    issues: list[str] = []
    input_rows: int = 0
    cancelled_rows: int = 0
    duplicate_valid_rows: int = 0
    orders: TrialMeasure | None = None
    rows: TrialMeasure | None = None


class TrialReview(BaseModel):
    revision: int
    fields: TrialFields | None = None
    columns: list[str]
    suggested: dict[str, str]
    period_candidates: dict[str, dict[str, list[str]]] = {}
    period_columns: dict[str, TrialColumns] = {}
    reused_periods: list[str] = []
    periods: list[TrialPeriod] = []
    decision: Literal["orders", "rows", "skip", "pending"] = "pending"
    stale: bool = False
    period_facts: dict[str, PeriodFacts] = {}


@dataclass
class Counts:
    valid: int = 0
    cancelled: int = 0
    complaints: int = 0
    flagged_ids: set[bytes] = field(default_factory=set)
    valid_ids: set[bytes] = field(default_factory=set)
    cancelled_ids: set[bytes] = field(default_factory=set)


def field_candidates(columns) -> dict[str, list[str]]:
    exact = sorted(set(columns))
    return {key: [c for c in exact if c.casefold() in aliases] for key, aliases in ALIASES.items()}


def suggest(columns: list[str]) -> dict[str, str]:
    return {k: v[0] for k, v in field_candidates(columns).items() if len(v) == 1}


def trial_fields_for(saved: dict, month: str) -> dict:
    return {**(saved.get("fields") or {}), **(saved.get("period_columns", {}).get(month) or {})}


def source_rate(blocks: list[dict]) -> str:
    matches = {
        str(Decimal(m))
        for b in blocks
        if not b["note"]
        for m in re.findall(r"投诉率\s*(?:为|是|：|:)?\s*(\d{1,3}(?:\.\d+)?)\s*[%％]", b["text"])
    }
    return next(iter(matches)) if len(matches) == 1 else ""


def month_before(month: str, delta: int) -> str:
    y, m = map(int, month.split("-"))
    index = y * 12 + m - 1 - delta
    return f"{index // 12}-{index % 12 + 1:02}"


def rate(a: int, b: int) -> str:
    return f"{Decimal(a) * 100 / Decimal(b):.2f}" if b else ""


def compute(
    month: str, source: str, expected: str, data, f: TrialFields, *,
    require_source: bool = True, progress: Callable[[int], None] | None = None,
) -> TrialPeriod:
    p = TrialPeriod(month=month, source=source, source_rate=expected)
    if require_source and not source:
        p.issues.append("未配对该期成稿")
    joined = Counts()
    total_rows = 0
    seen = set()
    target = (f.order, f.status, f.complaint)
    for name, raw in data:
        per_file: dict[str, Counts] = {}
        notes: dict[str, set[str]] = {}
        keys: dict[str, tuple[int, ...]] = {}

        def on_row(label, headers, entries, keys=keys, notes=notes, per_file=per_file):
            nonlocal total_rows
            total_rows += 1
            if total_rows > 250_000:
                raise ValueError("一次试算最多读取 25 万行，请缩小附件范围")
            if label not in keys:
                missing = [key for key in target if key not in headers]
                keys[label] = tuple(headers.index(k) for k in target) if not missing else ()
                if missing:
                    notes[label] = {f"缺少所选列：{'、'.join(missing)}"}
            if not keys[label]:
                return
            order, status, flag = (entries[i] for i in keys[label])
            if not (order and status and flag):
                notes.setdefault(label, set()).add("订单号、取消状态或投诉标记有空值")
                return
            c = per_file.setdefault(label, Counts())
            identity = hashlib.sha256(order.encode()).digest()
            if status.casefold() == f.cancelled.strip().casefold():
                c.cancelled += 1
                c.cancelled_ids.add(identity)
                return
            c.valid += 1
            c.valid_ids.add(identity)
            if flag.casefold() == f.flagged.strip().casefold():
                c.complaints += 1
                c.flagged_ids.add(identity)

        try:
            tables = inspect_material(name, raw, on_row=on_row,
                                      checkpoint=(lambda: progress(total_rows)) if progress else None)
        except ValueError as exc:
            p.issues.append(f"{name}：{exc}")
            continue
        for t in tables:
            if not t.rows or t.signature in seen:
                continue
            seen.add(t.signature)
            p.tables.append(f"{name} · {t.name}" if name != t.name else name)
            p.input_rows += t.rows
            if t.undated or t.months != [month]:
                p.issues.append(f"{t.name}：含错月、混月或未判定日期，不能混入本期试算")
            p.issues.extend(f"{t.name}：{reason}" for reason in sorted(notes.get(t.name, set())))
            c = per_file.get(t.name)
            if c:
                joined.valid += c.valid
                joined.cancelled += c.cancelled
                joined.complaints += c.complaints
                joined.valid_ids.update(c.valid_ids)
                joined.flagged_ids.update(c.flagged_ids)
                joined.cancelled_ids.update(c.cancelled_ids)
    if progress:
        progress(total_rows)
    if not p.input_rows and not p.issues:
        p.issues.append("缺少该期明细")
    p.cancelled_rows = joined.cancelled
    p.duplicate_valid_rows = joined.valid - len(joined.valid_ids)
    if joined.valid_ids & joined.cancelled_ids:
        p.issues.append("同一订单既有取消又有有效明细，请先核清状态口径")
    if p.issues:
        return p
    for model, a, b in (
        ("orders", len(joined.flagged_ids), len(joined.valid_ids)),
        ("rows", joined.complaints, joined.valid),
    ):
        r = rate(a, b)
        setattr(
            p,
            model,
            TrialMeasure(
                numerator=a,
                denominator=b,
                rate=r,
                matches_source=Decimal(r) == Decimal(expected) if r and expected else None,
            ),
        )
    return p


def comparisons(periods: list[TrialPeriod]):
    by_month = {p.month: p for p in periods}

    def delta(prior, current, model):
        if not prior:
            return ""
        a = getattr(prior, model)
        if not a or not a.denominator or not current.denominator:
            return ""
        return f"{(Decimal(current.numerator) / current.denominator - Decimal(a.numerator) / a.denominator) * 100:+.2f}"

    for p in periods:
        for model in ("orders", "rows"):
            result = getattr(p, model)
            if result:
                result.mom = delta(by_month.get(month_before(p.month, 1)), result, model)
                result.yoy = delta(by_month.get(month_before(p.month, 12)), result, model)
