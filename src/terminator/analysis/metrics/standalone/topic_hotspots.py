from __future__ import annotations

import re
from typing import Any

from terminator.analysis.metrics.standalone.top_topics import topic_meanings
from terminator.config.schema import MetricDefinition


def _thousands(value: Any) -> str:
    return "{:,}".format(int(value))


_UUID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", re.IGNORECASE)


def _example(text: str, province: str, limit: int = 60) -> str:
    body = " ".join(_UUID.sub("", str(text or "")).split())[:limit]
    return "%s（%s）" % (body, province) if province else body


class Module:
    module = "topic_hotspots"
    PARAM_KEYS = ("unit_text", "no_topic_text", "national_top_n", "province_top_n", "meaning_prompt", "pending_analysis")

    def build_query(self, definition: MetricDefinition, context: dict[str, Any]) -> None:
        return None

    def normalize(self, definition: MetricDefinition, response: dict[str, Any], context: dict[str, Any]) -> dict[str, Any]:
        unit = definition.text_param("unit_text", default="条")
        inputs = context["metric_inputs"]
        facts = inputs["facts"]
        assessment = (inputs.get("assessment") or {}).get("by_problem") or {}
        pending = definition.text_param("pending_analysis", default="需结合处理记录核查")
        ranked = [row for row in facts.get("ranked") or [] if row.get("problem")]
        national_top_n = definition.int_param("national_top_n", default=10)
        lead = ranked[:national_top_n]
        meanings, placeholders = topic_meanings(definition, lead, context, "national_rows")

        def cause(theme: str) -> tuple[str, str]:
            item = assessment.get(theme) or {}
            return str(item.get("cause_category") or ""), str(item.get("cause_analysis") or pending)

        national_rows = []
        for row in lead:
            category, analysis = cause(row["problem"])
            national_rows.append({
                "theme": row["problem"],
                "meaning": meanings.get(row["problem"], ""),
                "province_detail": row.get("province_detail", ""),
                "province_count": row.get("province_count", 0),
                "count": row.get("count", 0),
                "share_pct": row.get("share_pct", 0),
                "cause_category": category,
                "cause_analysis": analysis,
                "example": _example(row.get("example", ""), row.get("example_province", "")),
            })

        totals = facts.get("province_totals") or {}
        province_themes = facts.get("province_themes") or {}
        examples = facts.get("province_examples") or {}
        province_rows = []
        for province, total in sorted(totals.items(), key=lambda item: -item[1]):
            themes = province_themes.get(province) or {}
            if not themes:
                province_rows.append({
                    "province": province,
                    "theme": "",
                    "meaning": "",
                    "count": 0,
                    "total": total,
                    "share_pct": 0,
                    "cause_category": "",
                    "cause_analysis": definition.text_param("no_topic_text", default="本期无已识别主题的记录"),
                    "example": "",
                })
                continue
            theme, count = max(themes.items(), key=lambda item: (item[1], item[0]))
            category, analysis = cause(theme)
            sample = examples.get("%s|%s" % (province, theme)) or ""
            province_rows.append({
                "province": province,
                "theme": theme,
                "meaning": meanings.get(theme, ""),
                "count": count,
                "total": total,
                "share_pct": round(count / total * 100, 2) if total else 0,
                "cause_category": category,
                "cause_analysis": analysis,
                "example": _example(sample, province),
            })
        province_rows = province_rows[: definition.int_param("province_top_n", default=31)]
        top_national = national_rows[0] if national_rows else {}
        themed_rows = [row for row in province_rows if row.get("theme")]
        high_row = max(themed_rows, key=lambda row: float(row.get("share_pct") or 0)) if themed_rows else {}
        low_row = min(themed_rows, key=lambda row: float(row.get("share_pct") or 0)) if themed_rows else {}
        return {
            "id": definition.id,
            **placeholders,
            "national_rows": national_rows,
            "national_count": len(national_rows),
            "province_rows": province_rows,
            "province_count": len(province_rows),
            "national_top": top_national,
            "national_first_theme": top_national.get("theme", ""),
            "national_first_count": top_national.get("count", 0),
            "national_first_provinces": top_national.get("province_detail", ""),
            "national_total": sum(row.get("count", 0) for row in national_rows),
            "national_share": round(sum(row.get("share_pct", 0) for row in national_rows), 2),
            "province_concentrated": sum(1 for row in province_rows if float(row.get("share_pct") or 0) >= 40),
            "top_province": province_rows[0].get("province", "") if province_rows else "",
            "top_province_theme": province_rows[0].get("theme", "") if province_rows else "",
            "top_province_share": province_rows[0].get("share_pct", 0) if province_rows else 0,
            "top_share_province": high_row.get("province", ""),
            "top_share_theme": high_row.get("theme", ""),
            "top_share_pct": high_row.get("share_pct", 0),
            "low_share_province": low_row.get("province", ""),
            "low_share_theme": low_row.get("theme", ""),
            "low_share_pct": low_row.get("share_pct", 0),
            "list_text": "、".join(
                f"%s（%s{unit}，%s）" % (row["theme"], _thousands(row["count"]), row["province_detail"])
                for row in national_rows[:5]
            ),
        }
