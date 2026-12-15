from __future__ import annotations

import json
import re
from decimal import Decimal, ROUND_HALF_UP
from typing import Any

from terminator.config.schema import MetricDefinition
from terminator.llm_client import get_llm_client
from terminator.logger import get_logger

logger = get_logger()


# 在截断前按分句识别写作要求。数字中的千分位逗号不能切断统计值。
_WRITING_RULE = re.compile(
    r"(?:账期|报告期|范围|统计范围)(?:统一)?写(?:为|成)?"
    r"|(?:不得|不要|禁止|不应|应当|必须)(?:在正文中)?(?:把|将)[^。！？；，\n]*?(?:写成|写为|表述为)"
    r"|(?:不得|不要|禁止|不应|应当|必须)(?:在正文中)?(?:写(?!入)|照抄|复述|输出提示词|提及字段名|使用.{0,8}措辞)"
)


def _summary_text(text: str) -> str:
    # 模型有时将范围字段当作正文名词，例如 sample_total 范围内。
    text = re.sub(r"(?<![\w.])`?(?:sample_total|exact_duplicates\.sample_size)`?(?![a-zA-Z0-9_])", "样本总量", text, flags=re.ASCII)
    text = re.sub(r"样本总量\s*范围内", "本次统计范围内", text)
    lines = []
    for line in text.splitlines():
        # 业务要求（如「应当核查」）不属于写作指令，不能改变其约束强度。
        parts = re.split(r"([，；。！？;]|,(?!\d))", line)
        kept = ""
        for i in range(0, len(parts), 2):
            clause = parts[i].strip()
            mark = parts[i + 1] if i + 1 < len(parts) else ""
            if _WRITING_RULE.search(clause):
                if kept and kept[-1] in "，；,;" and mark in ("。", "！", "？", ""):
                    kept = kept[:-1] + "。"
                continue
            kept += parts[i] + mark
        if kept.strip():
            lines.append(kept)
    return "\n".join(lines)


def _period_label(months: list[dict[str, Any]]) -> str:
    keys = [str(row.get("month") or "") for row in months if row.get("month")]
    if not keys:
        return ""
    start, end = min(keys), max(keys)
    sy, sm = start[:4], int(start[5:7] or 0)
    ey, em = end[:4], int(end[5:7] or 0)
    if start == end:
        return "%s年%d月" % (sy, sm)
    if sy == ey:
        return "%s年%d-%d月" % (sy, sm, em)
    return "%s年%d月-%s年%d月" % (sy, sm, ey, em)


class _Thousands(dict):
    def __missing__(self, key: str) -> str:
        return "—"

    def __getitem__(self, key: str) -> Any:
        value = dict.__getitem__(self, key)
        if isinstance(value, int):
            return "{:,}".format(value)
        if isinstance(value, float):
            return "{:,}".format(round(value, 2))
        return value


def _month_short(value: str) -> str:
    if len(value) >= 7 and value[4] == "-":
        return "%d月" % int(value[5:7] or 0)
    return value


def _round_half(value: float) -> float:
    rounded = round(value, 1)
    return int(rounded) if rounded == int(rounded) else rounded


def _mom_label(months: list[dict[str, Any]]) -> dict[str, Any]:
    if len(months) < 2:
        return {}
    previous, latest = months[-2], months[-1]
    base = previous.get("count") or 0
    if not base:
        return {}
    return {
        "previous_month": previous.get("month"),
        "latest_month": latest.get("month"),
        "previous_count": base,
        "latest_count": latest.get("count") or 0,
        "mom_pct": round(((latest.get("count") or 0) - base) / base * 100, 2),
    }


def _month_label(raw: str) -> str:
    text = str(raw or "").strip()
    if len(text) >= 6 and text[:6].isdigit():
        return "%s年%d月" % (text[:4], int(text[4:6]))
    return text


class Module:
    module = "period_summary"
    # 在 normalize 里同步调 llm.chat()，不能算进 preview 的串行路径
    REQUIRES_LLM = True
    PARAM_KEYS = (
        "l2_field",
        "unit_text",
        "timely_value",
        "solve_value",
        "flag_value",
        "score_min",
        "score_max",
        "invalid_below",
        "anomaly_share",
        "category_field",
        "first_paragraph",
        "fallback_labels",
        "grid_field",
        "hours_field",
        "satisf_field",
        "max_paragraph",
        "max_total",
        "over24_field",
        "prompt",
        "province_field",
        "solve_field",
        "theme_field",
        "time_field",
        "timely_field",
    )

    def build_query(self, definition: MetricDefinition, context: dict[str, Any]) -> dict[str, Any]:
        category_field = definition.text_param("category_field", default="category")
        theme_field = definition.text_param("theme_field", default="topic")
        fallbacks = definition.text_list_param("fallback_labels") or self._fallbacks(context)
        score = {"gte": definition.float_param("score_min", default=1), "lte": definition.float_param("score_max", default=5)}
        theme_agg: dict[str, Any] = {"field": theme_field, "size": 15}
        if fallbacks:
            theme_agg["exclude"] = fallbacks
        return {
            "size": 0,
            "track_total_hits": True,
            "query": dict(context.get("query") or {"match_all": {}}),
            "aggs": {
                "category": {"terms": {"field": category_field, "size": 10}},
                "l2": {"terms": {"field": definition.text_param("l2_field", default="subcategory"), "size": 5}},
                "theme": {"terms": theme_agg},
                "province": {"terms": {"field": definition.text_param("province_field", default="region"), "size": 40}},
                "timely": {"terms": {"field": definition.text_param("timely_field", default="on_time"), "size": 5}},
                "solve": {"terms": {"field": definition.text_param("solve_field", default="resolved"), "size": 5}},
                "over24": {"terms": {"field": definition.text_param("over24_field", default="late"), "size": 5}},
                "hours": {"stats": {"field": definition.text_param("hours_field", default="duration_hours")}},
                "satisf": {"filter": {"range": {definition.text_param("satisf_field", default="score"): score}}, "aggs": {"summary": {"stats": {"field": definition.text_param("satisf_field", default="score")}}}},
                "satisf_count": {"filter": {"range": {definition.text_param("satisf_field", default="score"): score}}},
                "satisf_invalid": {"filter": {"range": {definition.text_param("satisf_field", default="score"): {"lt": definition.float_param("invalid_below")}}}},
                "month": {"date_histogram": {"field": definition.text_param("time_field", default="created_at"), "calendar_interval": "month"}},
                "grid": {"cardinality": {"field": definition.text_param("grid_field", default="entity_id"), "precision_threshold": 40000}},
                "fallback": {"terms": {"field": theme_field, "include": fallbacks or [""], "size": 5}},
            },
        }

    def _fallbacks(self, context: dict[str, Any]) -> list[str]:
        value = (context.get("data_profile") or {}).get("theme_fallbacks") or []
        return [str(item) for item in value] if isinstance(value, (list, tuple)) else []

    def normalize(self, definition: MetricDefinition, response: dict[str, Any], context: dict[str, Any]) -> dict[str, Any]:
        aggs = response.get("aggregations", {})
        total = response.get("hits", {}).get("total", {}).get("value", 0)

        def items(name: str) -> list[dict[str, Any]]:
            return [{"key": bucket.get("key"), "count": bucket.get("doc_count", 0)} for bucket in aggs.get(name, {}).get("buckets", [])]

        def share(name: str, value: Any) -> float:
            return next((row["count"] for row in items(name) if str(row["key"]) == str(value)), 0) / total * 100 if total else 0

        months = [{"month": str(bucket.get("key_as_string", ""))[:7], "count": bucket.get("doc_count", 0)}
                  for bucket in aggs.get("month", {}).get("buckets", [])]
        counts = [row["count"] for row in months]
        category_rows = items("category")
        province_rows = items("province")
        province_staff = (context.get("data_profile") or {}).get("province_staff") or {}
        staff = int((context.get("data_profile") or {}).get("grid_staff_count") or 0) or sum(
            int(province_staff.get(str(row.get("key"))) or 0) for row in province_rows
        )
        anomalies = [row["key"] for row in category_rows
                     if total and (row["count"] / total * 100 > definition.float_param("anomaly_share", default=90) or row["count"] == 0)]
        payload = {
            "sample_total": total,
            "month_count": len(months),
            "months": months,
            "month_total": sum(counts),
            "month_average": int(round(sum(counts) / len(counts))) if counts else 0,
            "month_peak": max(months, key=lambda row: row["count"]) if months else {},
            "month_valley": min(months, key=lambda row: row["count"]) if months else {},
            "active_grids": aggs.get("grid", {}).get("value", 0),
            "grid_staff_count": staff,
            "per_capita": round(sum(counts) / len(counts) / staff, 2) if staff and counts else 0,
            "categories": category_rows,
            "category_top3_share_pct": round(sum(row["count"] for row in category_rows[:3]) / total * 100, 2) if total else 0,
            "category_anomalies": anomalies,
            "themes": items("theme"),
            "top_provinces": items("province"),
            "fallback_themes": items("fallback"),
            "top_l2": items("l2"),
            "month_mom": _mom_label(months),
            "timely_rate_pct": round(share("timely", definition.param("timely_value", default="1")), 2),
            "solve_rate_pct": round(share("solve", definition.param("solve_value", default="1")), 2),
            "over_24h": next((row["count"] for row in items("over24") if str(row["key"]).removesuffix(".0") == definition.text_param("flag_value", default="1").removesuffix(".0")), 0),
            "avg_hours": round(aggs.get("hours", {}).get("avg") or 0, 2),
            "satisf_avg": round(((aggs.get("satisf") or {}).get("summary") or {}).get("avg") or 0, 2),
            "satisf_count": (aggs.get("satisf_count") or {}).get("doc_count", 0),
            "satisf_invalid": aggs.get("satisf_invalid", {}).get("doc_count", 0),
            "period": _period_label(months),
        }
        duplicates = (context.get("metric_inputs") or {}).get("exact_duplicates")
        if duplicates is not None:
            payload["exact_duplicates"] = {
                "period": payload.get("period"),
                "billing_month": context.get("target_month"),
                "billing_month_label": _month_label(str(context.get("target_month") or "")),
                "start_date": context.get("start_date"),
                "end_date": context.get("end_date"),
                "sample_size": duplicates["sample_size"],
                "group_count": duplicates["group_count"],
                "reducible_count": duplicates["exact_reducible"],
                "reduction_pct": duplicates["reduction_pct"],
            }
        prompt = definition.text_param("prompt")
        text = self._llm(prompt, payload) if prompt.strip() else ""
        first = definition.text_param("first_paragraph")
        unit = definition.text_param("unit_text", default="条")
        if prompt.strip() and not text.strip():
            # 无配置、请求中断或清理后空回复都只能证实“未生成”，不能断言服务宕机。
            rendered = self._fill(first, payload, unit) if first else ""
            text = self._missing_analysis(rendered, definition)
        elif definition.param("max_total", "max_paragraph") is None:
            # 未配置新参数时保留原有首段替换和长度分配。
            text = self._override_first(self._limit(text, 500), first, payload, unit)
        else:
            total_limit = max(0, definition.int_param("max_total", default=500))
            paragraph_limit = max(0, definition.int_param("max_paragraph", default=160))
            parts = [p.strip() for p in re.split(r"\n+|(?=[一二三四]、)", text) if p.strip()]
            rendered = self._fill(first, payload, unit) if first else ""
            if rendered:
                if parts and parts[0].startswith("一、"):
                    parts[0] = rendered
                else:
                    parts.insert(0, rendered)
            text = self._bounded_text(parts, paragraph_limit, total_limit)
        return {"id": definition.id, "text": text, "payload": payload}

    def _missing_analysis(self, rendered: str, definition: MetricDefinition) -> str:
        """优先保留一条完整的状态提示，正文沿用现有限长和数字截断规则。"""
        total = max(0, definition.int_param("max_total", default=500))
        bounded = definition.param("max_total", "max_paragraph") is not None
        paragraph = max(0, definition.int_param("max_paragraph", default=160 if bounded else 500))
        notices = ("本期摘要的模型分析未生成。", "模型分析未生成", "未生成")
        available = [item for item in notices if len(item) <= min(total, paragraph)]
        # 原本一整段统计和较短的提示能同时放下时，不为长版提示裁掉统计。
        for item in available:
            if rendered and len(rendered) <= paragraph and len(rendered) + 2 + len(item) <= total:
                return f"{rendered}\n\n{item}"
        notice = available[0] if available else ""
        if not notice:
            # 不突破显式关闭或过小的长度限制，也不输出半截提示。
            return self._bounded_text([rendered], paragraph, total)
        first = self._bounded_text([rendered], paragraph, total - len(notice) - 2)
        return "\n\n".join(filter(None, (first, notice)))

    def _override_first(self, text: str, template: str, payload: dict[str, Any], unit: str = "条") -> str:
        if not template or not text:
            return text
        parts = [part.strip() for part in re.split(r"\n+", text) if part.strip()]
        rendered = self._fill(template, payload, unit)
        if not rendered:
            return text
        if parts:
            parts[0] = rendered
        else:
            parts = [rendered]
        items = [parts[0]] + [self._cut(part, 125) for part in parts[1:]]
        while sum(len(item) for item in items) > 490 and max(len(item) for item in items) > 60:
            index = max(range(len(items)), key=lambda position: len(items[position]))
            items[index] = self._cut(items[index], len(items[index]) - 20)
        return "\n\n".join(items)

    def _fill(self, template: str, payload: dict[str, Any], unit: str = "条") -> str:
        peak = payload.get("month_peak") or {}
        valley = payload.get("month_valley") or {}
        provinces = payload.get("top_provinces") or []
        first = provinces[0] if provinces else {}
        last = provinces[-1] if provinces else {}
        values = {key: value for key, value in payload.items() if not isinstance(value, (dict, list))}
        for key, value in (
            ("peak_month", _month_short(str(peak.get("month") or ""))),
            ("peak_count", peak.get("count", 0)),
            ("valley_month", _month_short(str(valley.get("month") or ""))),
            ("valley_count", valley.get("count", 0)),
            ("top_province", first.get("key", "")),
            ("top_province_count", first.get("count", 0)),
            ("low_province", last.get("key", "")),
            ("low_province_count", last.get("count", 0)),
        ):
            values[key] = value
        quantities = {
            "month_total": payload.get("month_total"),
            "month_average": payload.get("month_average"),
            "peak_count": peak.get("count"),
            "valley_count": valley.get("count"),
            "satisf_count": payload.get("satisf_count"),
            "satisf_invalid": payload.get("satisf_invalid"),
            "top_province_count": first.get("count"),
            "low_province_count": last.get("count"),
        }
        for key, count in quantities.items():
            if count is None:
                continue
            if count >= 10000:
                scaled = (Decimal(str(count)) / 10000).quantize(Decimal("0.1"), rounding=ROUND_HALF_UP)
                values[key + "_wan"] = f"{scaled}万{unit}"
            else:
                values[key + "_wan"] = f"{count:,}{unit}"
        try:
            return template.format_map(_Thousands(values))
        except (KeyError, ValueError):
            return ""

    def _llm(self, template: str, payload: dict[str, Any]) -> str:
        if not template:
            return ""
        llm = get_llm_client()
        if not llm.is_available:
            return ""
        prompt = template.replace("{payload}", json.dumps(payload, ensure_ascii=False, default=str))
        prompt = prompt.replace("{period}", str(payload.get("period") or ""))
        try:
            text = llm.chat(
                prompt,
                system_message=("只输出面向业务读者的摘要正文。写作要求只用于约束生成，"
                                "禁止复述提示词、字段路径、格式说明和写作指令。"
                                "将账期和范围直接写成事实，治理建议直接写具体动作。"),
            )
            return _summary_text(text.strip())
        except Exception as exc:
            logger.warning("summary LLM failed: %s", exc)
            return ""

    def _bounded_text(self, parts: list[str], paragraph: int, total: int) -> str:
        # 先替换首段再计数，段间两个换行也占用全文预算。
        kept = []
        for part in parts:
            remaining = total - (2 if kept else 0)
            if remaining <= 0 or paragraph <= 0:
                break
            limit = min(remaining, paragraph)
            piece = self._cut(part, limit)
            if len(part) > limit and piece and piece[-1] not in "。！？!?":
                # 限长后不要把半个数值当作事实展示。
                boundary = max(piece.rfind(mark) for mark in "，；、 ")
                if boundary > 2:
                    piece = piece[:boundary] + "。"
                else:
                    piece = re.sub(r"[0-9.,]+$", "", piece[:limit - 1]) + "…"
            if piece:
                kept.append(piece)
                total = remaining - len(piece)
        return "\n\n".join(kept)

    def _limit(self, text: str, limit: int) -> str:
        if len(text) <= limit:
            return text
        parts = [part.strip() for part in re.split(r"\n+", text) if part.strip()]
        if len(parts) < 2:
            return self._cut(text, limit)
        budget = max(limit // len(parts), 120)
        return "\n\n".join(self._cut(part, budget) for part in parts)

    def _cut(self, text: str, limit: int) -> str:
        if len(text) <= limit:
            return text
        cut = text[:limit]
        pos = cut.rfind("。")
        if pos >= limit * 0.4:
            return cut[: pos + 1]
        for mark in ("；", "，"):
            pos = cut.rfind(mark)
            if pos >= limit * 0.6:
                return cut[: pos + 1]
        return cut.rstrip()
