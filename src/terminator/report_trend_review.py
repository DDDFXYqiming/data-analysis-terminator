"""Reconstruct only numeric observations backed by a selected source."""

from __future__ import annotations

import re
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, Field

from terminator.report_materials import months


class TrendPoint(BaseModel):
    month: str
    value: str | None
    source: str = ""


class TrendSource(BaseModel):
    index: int
    label: str
    kind: Literal["table", "image"]
    columns: list[str] = []


class TrendConfig(BaseModel):
    revision: int = Field(ge=0)
    mode: Literal["image", "table", "trial"]
    image: int | None = None
    table: int | None = None
    month_col: int = Field(0, ge=0)
    value_col: int = Field(1, ge=0)
    unit: str = Field("", max_length=30)
    title: str = Field("", max_length=120)
    original_month: str


class TrendReview(BaseModel):
    revision: int
    sources: list[TrendSource]
    trial_available: bool = False
    config: TrendConfig | None = None
    points: list[TrendPoint] = []
    decision: Literal["pending", "image", "series"] = "pending"
    stale: bool = False


class TrendDecision(BaseModel):
    revision: int = Field(ge=0)
    choice: Literal["pending", "image", "series"]


def sources(blocks):
    result = []
    for i, b in enumerate(blocks):
        if b["rows"]:
            result.append(TrendSource(index=i, label=b["position"], kind="table", columns=b["rows"][0]))
        if b["kind"] == "图片":
            following = (
                blocks[i + 1]["text"] if i + 1 < len(blocks) and blocks[i + 1]["kind"] == "图题" else ""
            )
            result.append(
                TrendSource(
                    index=i,
                    label=" · ".join(filter(None, [b["position"], following or b["text"]])),
                    kind="image",
                )
            )
    return result


def fill(series: dict[str, TrendPoint]) -> list[TrendPoint]:
    if not series:
        raise ValueError("没有可核对的趋势数据")

    def index(m):
        y, n = map(int, m.split("-"))
        return y * 12 + n - 1

    left, right = map(index, (min(series), max(series)))
    if right - left >= 60:
        raise ValueError("一次最多展示连续 60 个月，请拆分")
    result = []
    for n in range(left, right + 1):
        m = f"{n // 12}-{n % 12 + 1:02}"
        result.append(series.get(m, TrendPoint(month=m, value=None)))
    return result


def table_points(blocks, req):
    if req.table is None or not 0 <= req.table < len(blocks):
        raise ValueError("请选择包含月份与数值的原表")
    b = blocks[req.table]
    if (
        not b["rows"]
        or req.month_col == req.value_col
        or max(req.month_col, req.value_col) >= len(b["rows"][0])
    ):
        raise ValueError("请明确指定不同的月份轴与数值列")
    output = {}
    for row in b["rows"][1:]:
        if max(req.month_col, req.value_col) >= len(row):
            raise ValueError("原表行列不齐，请先核对原文")
        month = row[req.month_col].strip()
        raw = row[req.value_col].strip()
        if month.startswith(("合计", "总计", "表注", "说明")):
            continue
        found = months(month)
        if not re.fullmatch(r"20\d{2}(?:[-./]\d{1,2}|年\s*\d{1,2}月)", month) or len(found) != 1:
            raise ValueError("月份轴请用明确的 YYYY-MM 或 YYYY 年 M 月，不能猜测年份")
        m = found[0]
        if m in output:
            raise ValueError("同一月份有多行，不能推断如何归并")
        if raw.endswith(("%", "％")) and req.unit != "%":
            raise ValueError("数值列带百分号，请明确选择 % 单位")
        raw = raw.rstrip("%％").replace(",", "").replace("，", "").strip()
        if raw in {"", "—", "–", "-", "N/A", "NA"}:
            value = None
        elif re.fullmatch(r"[+-]?\d{1,15}(?:\.\d{1,8})?", raw):
            value = format(Decimal(raw), "f")
        else:
            raise ValueError("数值列含无法核实的内容，不能拟合或补值")
        output[m] = TrendPoint(month=m, value=value, source=b["position"])
    return fill(output)


def trial_points(payload):
    model = payload.get("decision")
    if model not in {"orders", "rows"}:
        raise ValueError("请先在试算区确认投诉率口径")
    output = {}
    for p in payload["periods"]:
        measure = p[model]
        val = measure["rate"] if measure and measure["denominator"] else None
        output[p["month"]] = TrendPoint(month=p["month"], value=val, source="、".join(p["tables"]))
    return fill(output)
