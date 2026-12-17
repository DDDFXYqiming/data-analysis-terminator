"""Build an ordinary profile only from reviewed material and existing metric modules."""

from __future__ import annotations

import html
import re
from datetime import date
from typing import Literal

from pydantic import BaseModel, Field

from terminator.report_fragments import Fragment, candidates
from terminator.report_materials import DATE_COLUMN, inspect_material

SCHEMA = {"order_id": "keyword", "order_status": "keyword", "complaint_flag": "keyword", "order_date": "date"}


Binding = Literal["valid", "complaints", "rate", "period"]
LIVE = {"valid": "{baseObjects}", "complaints": "{convertedObjects}", "rate": "{rate:pct}", "period": "本期"}
LIVE_METRIC = "history_order_conversion"


class HandoffRequest(BaseModel):
    revision: int = Field(ge=0)
    title: str = Field(min_length=1, max_length=120)
    month: str
    date_field: str = Field(min_length=1, max_length=256)
    keep_static: bool = False
    bindings: dict[str, Binding] = Field(default_factory=dict, max_length=200)


class HandoffReview(BaseModel):
    revision: int
    ready: bool
    periods: list[str]
    date_fields: list[str]
    static_positions: list[str]
    pending: int
    fragments: list[Fragment] = []
    profile: str = ""


class HandoffCreated(BaseModel):
    profile: str
    seed_rows: int
    reused: bool


def literal(value: str) -> str:
    # Keep uploaded markup and template syntax inert, including Markdown links/images.
    escaped = html.escape(value, quote=False)
    return re.sub(r"[\[\]{}\\`*_:!#~]", lambda m: f"&#{ord(m[0])};", escaped)


def title_text(value: str) -> str:
    safe = value.translate(str.maketrans("[]{}!*_<>\\`", "［］｛｝！＊＿＜＞＼｀"))
    return re.sub(r"[\r\n]", " ", safe).strip()[:120]


def eligible_fragments(blocks, confirmed, decisions):
    output = []
    for f in candidates(blocks):
        d = decisions.get(f.id) or {}
        if f.block not in confirmed or blocks[f.block]["level"] or not d.get("confirmed"):
            continue
        if d.get("kind") in {"metric", "period"}:
            output.append(f.model_copy(update={"kind": d["kind"], "source": d.get("source") or f.source}))
    return output


def bound_paragraph(text, selected, all_in_block, known):
    cursor = 0
    parts = []
    for f in all_in_block:
        parts.append(literal(text[cursor : f.start]))
        choice = selected.get(f.id)
        if choice:
            parts.append(LIVE[choice])
        else:
            parts.append(literal(f.original))
            if (known.get(f.id) or {}).get("kind", f.kind) != "fixed":
                parts.append("〔历史值，未绑定〕")
        cursor = f.end
    parts.append(literal(text[cursor:]))
    return {"type": "text", "metric": LIVE_METRIC, "text": "".join(parts)}


def profile_plan(req, fields, blocks, confirmed, name, fragment_decisions=None):
    aliases = [fields["order"], fields["status"], fields["complaint"], req.date_field]
    if len(set(aliases)) != len(aliases):
        raise ValueError("订单号、订单状态、投诉标记、日期必须用不同的列")
    metric = LIVE_METRIC
    pct = "history_complaint_pct"
    plan = {
        "name": name,
        "engine": "duckdb",
        "title": title_text(req.title),
        "fields": [
            {"name": k, "type": t, "alias": alias}
            for (k, t), alias in zip(SCHEMA.items(), aliases, strict=True)
        ],
        "metrics": [
            {
                "id": metric,
                "module": "object_conversion",
                "conversion_object_field": "order_id",
                "base_field": "order_status",
                "base_op": "ne",
                "base_value": fields["cancelled"].strip(),
                "conversion_field": "complaint_flag",
                "conversion_op": "eq",
                "conversion_value": fields["flagged"].strip(),
            },
            {
                "id": pct,
                "module": "metric_formula",
                "formula_expression": "complaints / valid",
                "formula_bindings": ["complaints=convertedObjects", "valid=baseObjects"],
                "formula_percent": True,
                "inputs": {"complaints": metric, "valid": metric},
            },
        ],
        "chapters": [],
        "sections": {},
    }
    live = {"id": "live_stats", "title": "本期投诉率", "renderer": "table_section", "metrics": [metric, pct]}
    plan["chapters"].append({"id": "current", "number": 1, "title": "本期重算", "sections": [live]})
    plan["sections"]["live_stats"] = {
        "blocks": [
            {
                "type": "template",
                "metric": metric,
                "text": "本期有效订单 **{baseObjects}** 单，涉及投诉 **{convertedObjects}** 单。",
            },
            {"type": "template", "metric": pct, "text": "本期投诉率 **{shown}**。"},
        ]
    }
    decision = fragment_decisions or {}
    eligible = {f.id: f for f in eligible_fragments(blocks, confirmed, decision)}
    mapped: dict[int, list[Fragment]] = {}
    for fid, choice in req.bindings.items():
        f = eligible.get(fid)
        if f is None or (f.kind == "period") != (choice == "period"):
            raise ValueError("片段未确认、来源已变或映射类型不匹配")
        mapped.setdefault(f.block, []).append(f)
    mapped_positions = set(mapped)
    if mapped:
        base = candidates(blocks)
        editing = []
        for i in sorted(mapped_positions):
            block = blocks[i]
            mapped_text = bound_paragraph(
                block["text"], req.bindings, [f for f in base if f.block == i], decision
            )
            editing.append(
                {"type": "text", "text": literal(f"原文位置 {block['position']} · 已绑定本期指标")}
            )
            editing.append(mapped_text)
        plan["sections"]["live_stats"]["blocks"].extend(editing)
    static = []
    for i in confirmed:
        b = blocks[i]
        if i in mapped_positions:
            continue
        if b["level"]:
            item = {
                "id": f"source_{i}",
                "title": title_text(b["text"]) or "来源标题",
                "renderer": "table_section",
                "metrics": [],
            }
            static.append(item)
            plan["sections"][item["id"]] = {"blocks": []}
            continue
        if not static:
            static.append(
                {"id": "source_intro", "title": "已确认原文", "renderer": "table_section", "metrics": []}
            )
            plan["sections"]["source_intro"] = {"blocks": []}
        prefix = f"历史静态资料 · {req.month} · {b['position']}（不是本期结果）"
        if b["rows"]:
            lines = ["| " + " | ".join(literal(x) for x in row) + " |" for row in b["rows"]]
            split = "| " + " | ".join("---" for _ in b["rows"][0]) + " |"
            value = "\n".join([lines[0], split, *lines[1:]])
        elif b["image"] or b["kind"] == "图片":
            value = "原图留在历史核对草稿；此方案只记录其来源，不把它当作本期图表。"
        else:
            value = literal(b["text"])
        plan["sections"][static[-1]["id"]]["blocks"].append(
            {"type": "text", "text": literal(prefix) + "\n\n" + value}
        )
    if static:
        plan["chapters"].append(
            {"id": "historical", "number": 2, "title": "历史静态参考", "sections": static}
        )
    return plan


def seed_rows(materials, fields, req):
    aliases = (fields["order"], fields["status"], fields["complaint"], req.date_field)
    pending = []
    signatures = set()
    seen = 0

    def is_case_variant(v, marker):
        return v.casefold() == marker.casefold() and v != marker

    for name, raw in materials:
        parts = {}

        def row(label, head, values, parts=parts):
            nonlocal seen
            seen += 1
            if seen > 125_000:
                raise ValueError("首次交接最多 12.5 万条明细，请缩小数据范围")
            if not all(k in head for k in aliases):
                raise ValueError("同期明细缺少所选列，未创建方案")
            order, status, flag, when = (values[head.index(k)] for k in aliases)
            if not (order and status and flag and when):
                raise ValueError("发现空订单号、状态、投诉标记或日期，未创建方案")
            if is_case_variant(status, fields["cancelled"].strip()) or is_case_variant(
                flag, fields["flagged"].strip()
            ):
                raise ValueError("请统一状态与投诉值的大小写，确认后再交接")
            try:
                parsed = date.fromisoformat(when[:10].replace("/", "-").replace(".", "-"))
            except ValueError as exc:
                raise ValueError("选定日期列中有无法识别的日期，请先修正为 YYYY-MM-DD") from exc
            if parsed.isoformat()[:7] != req.month:
                raise ValueError("日期字段含错月或混月，不能交接")
            parts.setdefault(label, []).append(dict(zip(SCHEMA, (order, status, flag, parsed), strict=True)))

        for t in inspect_material(name, raw, on_row=row):
            if t.rows and t.signature not in signatures:
                signatures.add(t.signature)
                pending.extend(parts[t.name])
    if not pending:
        raise ValueError("没有同期明细可交接，请补充附件")
    return pending


def date_columns(columns):
    return sorted(c for c in columns if c.casefold() in DATE_COLUMN)
