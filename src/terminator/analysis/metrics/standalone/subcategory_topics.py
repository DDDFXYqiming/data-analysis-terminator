from __future__ import annotations

from collections import Counter
from typing import Any

from terminator.config.schema import MetricDefinition


def _short(text: str, province: str = "", limit: int = 60) -> str:
    body = " ".join(str(text or "").split())[:limit]
    return "%s（%s）" % (body, province) if province else body


class Module:
    module = "subcategory_topics"
    PARAM_KEYS = ("unit_text", "top_n", "themes_per_row", "pending_analysis")

    def build_query(self, definition: MetricDefinition, context: dict[str, Any]) -> None:
        return None

    def normalize(self, definition: MetricDefinition, response: dict[str, Any], context: dict[str, Any]) -> dict[str, Any]:
        unit = definition.text_param("unit_text", default="条")
        inputs = context["metric_inputs"]
        facts = inputs["facts"]
        assessment = (inputs.get("assessment") or {}).get("by_problem") or {}
        pending = definition.text_param("pending_analysis", default="需结合处理记录核查")
        sample_size = int(facts.get("sample_size") or 0)
        buckets: dict[tuple[str, str], dict[str, Any]] = {}
        for theme, rows in (facts.get("composition") or {}).items():
            for row in rows:
                level2 = str(row.get("level2") or "")
                if not level2:
                    continue
                key = (str(row.get("level1") or ""), level2)
                bucket = buckets.setdefault(key, {
                    "level1": key[0],
                    "level2": level2,
                    "count": 0,
                    "themes": Counter(),
                    "objects": Counter(),
                    "example": "",
                    "province": "",
                    "best": -1,
                })
                count = int(row.get("count") or 0)
                bucket["count"] += count
                bucket["themes"][theme] += count
                if row.get("business_object"):
                    bucket["objects"][str(row["business_object"])] += count
                if count > bucket["best"]:
                    bucket["best"] = count
                    bucket["example"] = str(row.get("example") or "")
                    bucket["province"] = str(row.get("province") or "")
        rows = []
        for bucket in buckets.values():
            themes = bucket["themes"].most_common(definition.int_param("themes_per_row", default=3))
            top_theme = themes[0][0] if themes else ""
            item = {}
            for name, _ in bucket["themes"].most_common():
                candidate = assessment.get(name) or {}
                if candidate.get("cause_analysis"):
                    item = candidate
                    break
            rows.append({
                "level1": bucket["level1"],
                "level2": bucket["level2"],
                "theme_labels": "；".join(f"%s %s{unit}" % (name, "{:,}".format(count)) for name, count in themes),
                "theme_first": top_theme,
                "theme_count": len(bucket["themes"]),
                "object": bucket["objects"].most_common(1)[0][0] if bucket["objects"] else "",
                "count": bucket["count"],
                "share_pct": round(bucket["count"] / sample_size * 100, 2) if sample_size else 0,
                "cause_category": str(item.get("cause_category") or ""),
                "cause_analysis": str(item.get("cause_analysis") or pending),
                "example": _short(bucket["example"], bucket["province"]),
            })
        rows.sort(key=lambda row: -row["count"])
        top = rows[: definition.int_param("top_n", default=12)]
        return {
            "id": definition.id,
            "rows": top,
            "level2_count": len(rows),
            "covered_count": sum(row["count"] for row in rows),
            "covered_share": round(sum(row["count"] for row in rows) / sample_size * 100, 2) if sample_size else 0,
            "first_level2": top[0]["level2"] if top else "",
            "first_count": top[0]["count"] if top else 0,
            "first_themes": top[0]["theme_labels"] if top else "",
        }
