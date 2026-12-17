"""Build an ordinary profile only from reviewed material and existing metric modules."""

from __future__ import annotations

import html
import re
from datetime import date
from typing import Literal

from pydantic import BaseModel, Field

from terminator.analysis.metrics.standalone.archive_rollforward_series import METRIC as ROLLFORWARD_METRIC
from terminator.report_fragments import Fragment, candidates
from terminator.report_materials import DATE_COLUMN, inspect_material

SCHEMA = {"order_id": "keyword", "order_status": "keyword", "complaint_flag": "keyword", "order_date": "date"}
STORES = {"store_name": "keyword", "operating_days": "integer"}


def handoff_schema(stores):
    return {**SCHEMA, **STORES} if stores else SCHEMA


Binding = Literal["valid", "complaints", "rate", "period"]
LIVE = {"valid": "{baseObjects}", "complaints": "{convertedObjects}", "rate": "{rate:pct}"}
LIVE_METRIC = "history_order_conversion"
RATE_METRIC = "history_complaint_pct"
ORDER_MODULE = "object_conversion"
RATE_MODULE = "metric_formula"
_HISTORICAL_HEADING_PREFIX = "history_chapter_"


class HandoffRequest(BaseModel):
    revision: int = Field(ge=0)
    title: str = Field(min_length=1, max_length=120)
    month: str
    date_field: str = Field(min_length=1, max_length=256)
    keep_static: bool = False
    include_stores: bool = False
    include_trend: bool = False
    include_judgments: bool = False
    bindings: dict[str, Binding] = Field(default_factory=dict, max_length=200)
    static_evidence: dict[int, str] = Field(default_factory=dict, max_length=60)


class HandoffModuleStep(BaseModel):
    id: str
    module: str
    label: str
    depends_on: list[str] = []


def handoff_modules() -> list[HandoffModuleStep]:
    return [
        HandoffModuleStep(id=LIVE_METRIC,module=ORDER_MODULE,label="排除取消，按订单去重并统计分子、分母"),
        HandoffModuleStep(id=RATE_METRIC,module=RATE_MODULE,label="用投诉订单数除以有效订单数",
                          depends_on=[LIVE_METRIC]),
    ]


class StaticEvidenceSource(BaseModel):
    index: int
    position: str
    kind: str
    image: bool
    limitation: str = ""


class StaticEvidenceAttachment(BaseModel):
    id: str
    name: str


class HandoffReview(BaseModel):
    revision: int
    ready: bool
    periods: list[str]
    date_fields: list[str]
    date_fields_by_period: dict[str, list[str]] = {}
    fields_by_period: dict[str, dict[str, str]] = {}
    module_steps: list[HandoffModuleStep] = []
    static_sources: list[StaticEvidenceSource] = []
    static_attachments: list[StaticEvidenceAttachment] = []
    static_positions: list[str]
    pending: int
    stores_ready: bool = False
    stores_month: str = ""
    trend_ready: bool = False
    judgment_count: int = 0
    fragments: list[Fragment] = []
    profile: str = ""


class HandoffCreated(BaseModel):
    profile: str
    seed_rows: int
    reused: bool


def literal(value: str) -> str:
    escaped = html.escape(value, quote=False)
    return re.sub(r"[\[\]{}\\`*_:!#~]", lambda m: f"&#{ord(m[0])};", escaped)


def title_text(value: str) -> str:
    safe = value.translate(str.maketrans("[]{}!*_<>\\`", "［］｛｝！＊＿＜＞＼｀"))
    return re.sub(r"[\r\n]", " ", safe).strip()[:120]


def period_binding(fragment):
    raw = fragment.original.strip()
    if re.fullmatch(r"\d{1,2}\s*月", raw):
        return "{monthLabelSpaced}" if any(c.isspace() for c in raw) else "{monthLabelShort}"
    if re.fullmatch(r"20\d{2}年\s*\d{1,2}月", raw):
        return "{monthLabel}"
    match = re.fullmatch(r"20\d{2}([-./])\d{1,2}", raw)
    if match:
        return {"-": "{monthLabelIso}", "/": "{monthLabelSlash}", ".": "{monthLabelDot}"}[match[1]]
    return None


def eligible_fragments(blocks, confirmed, decisions):
    output = []
    for f in candidates(blocks):
        d = decisions.get(f.id) or {}
        if f.block not in confirmed or blocks[f.block]["level"] or not d.get("confirmed"):
            continue
        if d.get("kind") == "metric" or (d.get("kind") == "period" and period_binding(f)):
            output.append(f.model_copy(update={"kind": d["kind"], "source": d.get("source") or f.source}))
    return output


def bound_paragraph(text, selected, all_in_block, known):
    cursor = 0
    parts = []
    for f in all_in_block:
        parts.append(literal(text[cursor : f.start]))
        choice = selected.get(f.id)
        if choice:
            parts.append(period_binding(f) if choice == "period" else LIVE[choice])
        else:
            parts.append(literal(f.original))
            if (known.get(f.id) or {}).get("kind", f.kind) != "fixed":
                parts.append("〔历史值，未绑定〕")
        cursor = f.end
    parts.append(literal(text[cursor:]))
    return {"type": "text", "metric": LIVE_METRIC, "text": "".join(parts)}


def static_heading_markers(chapters):
    # A named empty summary requests a heading in full Word/Markdown
    # exports without inserting any synopsis or changing section prose.
    return {ch["id"]: [] for ch in chapters if ch["id"].startswith(_HISTORICAL_HEADING_PREFIX)}


def styled_source_literal(block):
    text = block["text"]
    emphasized = block.get("emphasis", [])
    if not emphasized:
        return literal(text)
    ranges = []
    for term in emphasized:
        if term and text.count(term) == 1:
            start = text.index(term)
            ranges.append((start, start+len(term)))
    parts, cursor = [], 0
    for start,end in sorted(ranges):
        if start < cursor:
            continue
        parts.extend((literal(text[cursor:start]), "**"+literal(text[start:end])+"**"))
        cursor = end
    return "".join(parts)+literal(text[cursor:])


def _static_handoff(plan, blocks, confirmed, mapped, month, evidence):
    """Restore native chapter/section structure without promoting deeper headings.

    All source headings delimit their own material, including headings the user
    did not confirm. A confirmed paragraph cannot move under an unrelated heading
    simply because the heading immediately above it was left unconfirmed.
    """
    visible = (set(confirmed) | set(evidence)) - mapped
    root = min((b["level"] for b in blocks if b["level"]), default=1)
    chapter = section = None
    source_chapters = []

    def add_chapter(key, title):
        item = {"id": key, "number": len(plan["chapters"]) + 1, "title": title, "sections": []}
        plan["chapters"].append(item)
        source_chapters.append(item)
        return item

    def fallback_chapter(i):
        key = "historical" if not any(c["id"] == "historical" for c in source_chapters) else f"historical_extra_{i}"
        return add_chapter(key, "历史静态参考")

    def add_section(ch, key, title):
        item = {"id": key, "title": title, "renderer": "table_section", "metrics": []}
        ch["sections"].append(item)
        body = plan["sections"][key] = {"blocks": []}
        return body["blocks"]

    for i, b in enumerate(blocks):
        level = b["level"]
        if level == root:
            chapter = None
            if i in visible:
                title = title_text(b["text"]) or "来源标题"
                chapter = add_chapter(f"{_HISTORICAL_HEADING_PREFIX}{i}", "历史静态参考｜" + title)
            section = None
            continue
        if level == root + 1:
            section = None
            if i in visible:
                if chapter is None:
                    chapter = fallback_chapter(i)
                section = add_section(chapter, f"source_{i}", title_text(b["text"]) or "来源标题")
            continue
        if i not in visible:
            continue
        if chapter is None:
            chapter = fallback_chapter(i)
        if section is None:
            key = "source_intro" if "source_intro" not in plan["sections"] else f"source_intro_{i}"
            section = add_section(chapter, key, "已确认原文")
        prefix = f"历史静态资料 · {month} · {b['position']}（不是本期结果）"
        retained = evidence.get(i)
        if retained is not None:
            if retained.get("raster"):
                section.append({
                    "type": "text",
                    "text": literal(prefix + " · " + retained["label"]),
                    "history_raster": retained["raster"],
                    "history_caption": f"{month} · {b['position']} · {retained['label']}",
                })
                continue
            value = "**历史原文摘录（未核实）**\n\n" + literal(b["original"][:8000])
        elif level:
            value = f"**原 {level} 级标题：** " + literal(b["text"])
        elif b["rows"]:
            lines = ["| " + " | ".join(literal(x) for x in row) + " |" for row in b["rows"]]
            split = "| " + " | ".join("---" for _ in b["rows"][0]) + " |"
            value = "\n".join([lines[0], split, *lines[1:]])
        elif b["image"] or b["kind"] == "图片":
            value = "原图留在历史核对草稿；此方案只记录其来源，不把它当作本期图表。"
        elif b["kind"] in ("图题","表注"):
            value = f"**历史{b['kind']}：** " + literal(b["text"])
        else:
            value = styled_source_literal(b)
        item = {"type": "text", "text": literal(prefix) + "\n\n" + value}
        if retained is None and b.get("emphasis") and not level and not b["rows"]:
            item["history_emphasis"] = True
        section.append(item)

    for ch in source_chapters:
        if not ch["sections"]:
            add_section(ch, "source_" + ch["id"], "已确认原文")
        for item in ch["sections"]:
            body = plan["sections"][item["id"]]["blocks"]
            if not body:
                body.append({"type": "text", "text": "此处仅保留已确认的原章节标题；没有已确认的正文。"})
    return source_chapters


def profile_plan(req, fields, blocks, confirmed, name, fragment_decisions=None, stores=None,
                 *, source_month=None, judgments=None, static_evidence=None, period_context=None,
                 prior_trend=None, store_comparison=()):
    aliases = [fields["order"], fields["status"], fields["complaint"], req.date_field]
    if stores:
        aliases.extend((stores["store"], stores["days"]))
    if len(set(aliases)) != len(aliases):
        raise ValueError("订单号、订单状态、投诉标记、日期必须用不同的列")
    metric = LIVE_METRIC
    pct = RATE_METRIC
    plan = {
        "name": name,
        "engine": "duckdb",
        "title": title_text(req.title),
        "fields": [
            {"name": k, "type": t, "alias": alias}
            for (k, t), alias in zip(handoff_schema(stores).items(), aliases, strict=True)
        ],
        "metrics": [
            {
                "id": metric,
                "module": ORDER_MODULE,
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
                "module": RATE_MODULE,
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

    if req.include_trend or "period" in req.bindings.values():
        plan["metrics"][0]["conversion_month_field"] = "order_date"

    def section(key, title, metric, items):
        plan["chapters"][0]["sections"].append(
            {"id": key, "title": title, "renderer": "table_section", "metrics": [metric]}
        )
        plan["sections"][key] = {"blocks": items}

    if stores:
        store_metric = "history_store_ranking"
        sequence = {
            "days": [{"key": "days_max", "order": "desc"}, {"key": "orders", "order": "desc"}],
            "store": [],
        }.get(stores.get("sort"), [{"key": "orders", "order": "desc"}])
        wording = {"days": "按营业天数上限降序、同天数按订单量", "store": "按门店名称顺序"}.get(
            stores.get("sort"), "按有效订单数降序"
        )
        plan["metrics"].append(
            {
                "id": store_metric,
                "module": "aggregate",
                "dimensions": [{"key": "store", "field": "store_name"}],
                "measures": [
                    {"key": "orders", "op": "distinct", "field": "order_id"},
                    {"key": "days_min", "op": "min", "field": "operating_days", "precision": 0},
                    {"key": "days_max", "op": "max", "field": "operating_days", "precision": 0},
                ],
                "sort": [*sequence, {"key": "store", "order": "asc"}],
            }
        )
        # Keep both bounds visible so conflicting reports of operating days
        # cannot quietly turn into a single asserted number.
        section(
            "live_stores",
            "本期门店排行",
            store_metric,
            [
                {
                    "type": "text",
                    "text": f"按门店内有效订单号去重，{wording}；不限制前几名或最低营业天数。营业天数上下限不一致时请核对明细。",
                },
                {
                    "type": "table",
                    "metric": store_metric,
                    "rows": "items",
                    "title": "本期门店排行",
                    "columns": [
                        {"key": "store", "label": "门店"},
                        {"key": "orders", "label": "有效订单", "format": "int"},
                        {"key": "days_min", "label": "营业天数（最小）", "format": "int"},
                        {"key": "days_max", "label": "营业天数（最大）", "format": "int"},
                    ],
                },
            ],
        )
        complaints_by_store = "history_store_complaints"
        conversion = {k:v for k,v in plan["metrics"][0].items() if k!="conversion_month_field"}
        plan["metrics"].append({**conversion,"id":complaints_by_store,"conversion_group_field":"store_name"})
        section("live_store_complaints","本期分门店投诉订单",complaints_by_store,[
            {"type":"text","text":"按同一期间和确认口径在门店内去重；跨门店出现的同一订单不能把各店结果相加充当全区结果。"},
            {"type":"table","metric":complaints_by_store,"rows":"groupRows","title":"本期分门店投诉订单",
             "columns":[{"key":"group","label":"门店"},{"key":"base","label":"有效订单","format":"int"},
                         {"key":"converted","label":"投诉订单","format":"int"}]},
        ])
        if source_month:
            if store_comparison:
                text=[f"{source_month} → {req.month} 门店投诉变化（交接时两期已确认明细，各店按同名键对齐；不是重跑产生的本期事实）："]
                for store,before,current in store_comparison:
                    text.append(f"- {literal(str(store))}：{before} → {current}")
                table="\n".join(text)
            else:
                table="缺少同门店键、同范围的已核历史明细，未作跨期门店投诉比较。"
            plan["sections"]["live_store_complaints"]["blocks"].append({"type":"text","text":table})
    if req.include_trend:
        # Same confirmed numerator/denominator for headline, original prose and trend.
        trend_metric = ROLLFORWARD_METRIC if prior_trend else metric
        if prior_trend:
            plan["metrics"].append({"id":trend_metric,"module":ROLLFORWARD_METRIC,"inputs":{"source":metric}})
        section(
            "live_trend",
            "月度投诉率趋势",
            trend_metric,
            [
                {
                    "type": "chart",
                    "metric": trend_metric,
                    "rows": "groupRows",
                    "label": "group",
                    "value": "pct",
                    "chart_type": "line",
                    "title": "月度投诉率趋势",
                    "unit": "%",
                    "chart_options": {"series_field": "scopeType", "ylabel": "投诉率 (%)"},
                },
                {
                    "type": "table",
                    "metric": trend_metric,
                    "rows": "groupRows",
                    "title": "月度投诉率明细",
                    "columns": [
                        {"key": "group", "label": "月份"},
                        {"key": "base", "label": "有效订单", "format": "int"},
                        {"key": "converted", "label": "投诉单", "format": "int"},
                        {"key": "pct", "label": "投诉率（%）", "format": "float"},
                        {"key": "state", "label": "状态"},
                    ],
                },
            ],
        )
        if prior_trend:
            plan["sections"]["live_trend"]["blocks"].insert(0,{"type":"template","metric":trend_metric,"text":"{history_note}"})
        elif source_month:
            plan["sections"]["live_trend"]["blocks"].insert(0,{
                "type":"text","text":f"上期对照：{source_month} 缺少同口径、可核实试算，不向本期趋势补数。"
            })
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
    if period_context:
        plan["chapters"][0]["sections"].append({
            "id":"handoff_period_facts","title":"续做时的两期口径记录","renderer":"table_section","metrics":[],
        })
        plan["sections"]["handoff_period_facts"]={"blocks":[
            {"type":"text","text":"下面是交接时核对的指定期间记录，不是重新计算的指标，也不沿用至后续月份。"},
            *[{"type":"text","text":literal(line)} for line in period_context],
        ]}
    static = _static_handoff(plan, blocks, confirmed, mapped_positions, source_month or req.month, static_evidence or {})
    if judgments:
        section_id = "judgment_archive"
        section = {"id": section_id, "title": "人工复核留痕", "renderer": "table_section", "metrics": []}
        if len(static) == 1 and static[0]["id"] == "historical":
            static[0]["sections"].append(section)
        else:
            key = "historical" if not static else "historical_judgments"
            plan["chapters"].append({
                "id": key, "number": len(plan["chapters"]) + 1, "title": "历史静态参考", "sections": [section]
            })
        notes = [{
            "type": "text",
            "text": "以下是交接时保留的历史复核快照；不是本次计算结果、因果证明或以后期间的规则。",
        }]
        labels = {"human": "原报告人工判断", "model": "原报告模型文字", "mixed": "人机协作文字"}
        for index, (judgment, advice) in sorted(judgments.items()):
            b = blocks[index]
            action = {"retain":"保留原话", "reject":"拒绝建议", "adopt":"采纳经人工审阅的建议",
                      "revise":"人工修订"}[judgment.action]
            terms = [
                f"人工决定 · {judgment.month} · {action}",
                f"原话 · {source_month} · {b['position']} · {labels.get(advice.get('author'), '来源未核实')}：{b['text']}",
                f"复核说明：{judgment.note}",
            ]
            if judgment.action in ("adopt", "revise"):
                author_note = "（AI 辅助拟稿，经人工审阅）" if getattr(judgment,"ai_assisted",False) else ""
                terms.append(f"{judgment.month} 审阅正文{author_note}：{judgment.candidate}")
            current_rate = getattr(judgment, "current_rate", "")
            if current_rate:
                terms.append(f"留存证据：{judgment.month} 订单投诉率 {current_rate}%"
                             + (f"；上期同口径 {judgment.prior_rate}%" if judgment.prior_rate else ""))
            if getattr(judgment, "rate_conflict", False):
                terms.append("人工保留了与本期试算不同的数字表述；不可作为已核实统计。")
            notes.append({"type": "text", "text": "\n\n".join(literal(t) for t in terms)})
        plan["sections"][section_id] = {"blocks": notes}
    return plan


def seed_rows(materials, fields, req, stores=None):
    aliases = (fields["order"], fields["status"], fields["complaint"], req.date_field)
    if stores:
        aliases += (stores["store"], stores["days"])
    schema = handoff_schema(stores)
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
            order, status, flag, when, *store_values = (values[head.index(k)] for k in aliases)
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
            values = (order, status, flag, parsed)
            if stores:
                name, days = store_values
                if not name or not re.fullmatch(r"\d{1,9}", days):
                    raise ValueError("门店或营业天数缺失或无效，不能把未知天数当作零")
                values += (name, int(days))
            parts.setdefault(label, []).append(dict(zip(schema, values, strict=True)))

        for t in inspect_material(name, raw, on_row=row):
            if t.rows and t.signature not in signatures:
                signatures.add(t.signature)
                pending.extend(parts[t.name])
    if not pending:
        raise ValueError("没有同期明细可交接，请补充附件")
    return pending


def comparable_store_complaints(prior_rows,current_rows,prior_fields,current_fields,prior_totals,current_totals):
    """Only align unambiguous, exactly matching stable store names within matching scope."""
    def counts(rows,fields,totals):
        ownership, flagged = {}, set()
        for row in rows:
            if row["order_status"]==fields["cancelled"].strip():
                continue
            key,store=row["order_id"],row["store_name"]
            if key in ownership and ownership[key]!=store:
                return None
            ownership[key]=store
            if row["complaint_flag"]==fields["flagged"].strip():
                flagged.add(key)
        if len(ownership)!=totals["denominator"] or len(flagged)!=totals["numerator"]:
            return None
        stores=dict.fromkeys(ownership.values(),0)
        for key in flagged:
            stores[ownership[key]]+=1
        return stores
    before=counts(prior_rows,prior_fields,prior_totals)
    current=counts(current_rows,current_fields,current_totals)
    if before is None or current is None or set(before)!=set(current) or len(current)>60:
        return []
    return [(key,before[key],current[key]) for key in sorted(current)]


def date_columns(columns):
    return sorted(c for c in columns if c.casefold() in DATE_COLUMN)
