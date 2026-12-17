"""Locate reviewable fragments; equal values are never treated as a single reference."""

from __future__ import annotations

import re
from typing import Literal

from pydantic import BaseModel, Field

FragmentKind = Literal["fixed", "period", "metric", "unknown"]
PERIOD = r"20\d{2}(?:年\s*\d{1,2}月|[-./]\d{1,2}(?:[-./]\d{1,2})?)|\d{1,2}\s*月"
NUMBER = r"[+-]?(?:\d{1,3}(?:[,，]\d{3})+|\d+)(?:\.\d+)?(?:[%％]|\s*个百分点)?"
TOKEN = re.compile(rf"(?P<period>{PERIOD})(?![\d%％])|(?P<number>{NUMBER})")
FIXED = re.compile(r"(?:门店(?:编号)?|编号|工号|第)\s*$|(?:试行|阈值|门槛|至少|不足|不满)\s*$")
EVIDENCE = re.compile(
    r"((?:(?:有效|取消|已结算|全部|新增|涉及投诉|投诉|回访)\s*)?(?:订单(?:量|数)?|投诉率|响应率|投诉|回访))\s*(?:共计|合计|共|为|：|:|有)?\s*$"
)
UNIT = re.compile(r"^\s*(元|笔|单|天|件|人|家|小时|分钟)")


class Fragment(BaseModel):
    id: str
    block: int
    start: int
    end: int
    original: str
    context: str
    kind: FragmentKind
    unit: str = ""
    source: str = ""


class FragmentDraft(BaseModel):
    kind: FragmentKind
    source: str = Field("", max_length=160)
    confirmed: bool = False


class FragmentPlan(BaseModel):
    revision: int = Field(ge=0)
    decisions: dict[str, FragmentDraft] = Field(default_factory=dict, max_length=600)
    next_month: str = ""
    values: dict[str, str] = Field(default_factory=dict, max_length=600)


class FragmentReview(FragmentPlan):
    candidates: list[Fragment]
    preview: dict[int, str]


def candidates(blocks: list[dict]) -> list[Fragment]:
    found = []
    for i, b in enumerate(blocks):
        if b["rows"] or b["note"] or b["kind"] in ("代码示例", "图片", "页眉页脚", "注释"):
            continue
        text = b["text"]
        for m in TOKEN.finditer(text):
            a, z = m.span()
            original = m[0]
            before = text[max(0, a - 44) : a]
            after = text[z : z + 18]
            if m.lastgroup == "period":
                kind, source, unit = "period", "报告期间", ""
            else:
                match = EVIDENCE.search(before)
                u = UNIT.match(after)
                unit = (
                    original[-1:]
                    if original.endswith(("%", "％"))
                    else "个百分点"
                    if original.endswith("个百分点")
                    else u[1]
                    if u
                    else ""
                )
                if FIXED.search(before) or original.lstrip("+-").startswith("00"):
                    kind, source = "fixed", "标识或固定条件"
                elif match:
                    kind, source = "metric", match[1]
                else:
                    kind, source = "unknown", ""
            found.append(
                Fragment(
                    id=f"{i}:{a}:{z}",
                    block=i,
                    start=a,
                    end=z,
                    original=original,
                    context=text[max(0, a - 38) : min(len(text), z + 38)],
                    kind=kind,
                    unit=unit,
                    source=source,
                )
            )
            if len(found) >= 600:
                return found
    return found


def month_text(value: str, original: str) -> str:
    y, m = map(int, value.split("-"))
    if re.match(r"^\d{1,2}\s*月$", original):
        return f"{m}月" if " " not in original else f"{m} 月"
    if "年" in original and original.endswith("月"):
        return f"{y}年{m}月"
    if re.fullmatch(r"20\d{2}[-./]\d{1,2}", original):
        return f"{y}{original[4]}{m:02}"
    # A full cutoff date is not a month. Never substitute a day implicitly.
    return original


def format_metric(value: str, f: Fragment) -> str:
    value = value.strip()
    if len(value) > 36:
        raise ValueError("对照数值过长")
    suffix = (
        f.original[-1:]
        if f.original.endswith(("%", "％"))
        else " 个百分点"
        if f.original.endswith(" 个百分点")
        else "个百分点"
        if f.original.endswith("个百分点")
        else ""
    )
    tail = re.search(r"\s*([%％]|个百分点)$", value)
    if tail:
        normalized = "%" if tail[1] in ("%", "％") else tail[1]
        expected = "%" if suffix in ("%", "％") else suffix.strip()
        if normalized != expected:
            raise ValueError("对照数值单位必须与原片段一致")
        value = value[: tail.start()]
    value = value.replace(",", "").replace("，", "")
    if not re.fullmatch(r"[+-]?\d+(?:\.\d+)?", value):
        raise ValueError("请输入数字，对照会保留原单位")
    left, sep, right = value.partition(".")
    if "," in f.original or "，" in f.original:
        sign = left[0] if left.startswith(("+", "-")) else ""
        left = sign + format(int(left.lstrip("+-")), ",")
        if "，" in f.original:
            left = left.replace(",", "，")
    decimal = re.search(r"\.(\d+)", f.original)
    places = len(decimal[1]) if decimal else 0
    if places > len(right):
        sep, right = ".", right.ljust(places, "0")
    return left + sep + right + suffix


def project(blocks: list[dict], found: list[Fragment], plan: FragmentPlan) -> dict[int, str]:
    edits: dict[int, list[tuple[int, int, str]]] = {}
    for f in found:
        d = plan.decisions.get(f.id)
        if not d or not d.confirmed:
            continue
        if d.kind == "period" and plan.next_month:
            updated = month_text(plan.next_month, f.original)
        elif d.kind == "metric" and plan.values.get(f.id, "").strip():
            updated = format_metric(plan.values[f.id], f)
        else:
            continue
        if updated != f.original:
            edits.setdefault(f.block, []).append((f.start, f.end, updated))
    result = {}
    for i, items in edits.items():
        raw = blocks[i]["text"]
        for a, z, updated in reversed(items):
            raw = raw[:a] + updated + raw[z:]
        result[i] = raw
    return result
