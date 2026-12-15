from __future__ import annotations

from typing import Any

from terminator.analysis.metrics.standalone._record_scan import label_map
from terminator.analysis.metrics.standalone.topic_facts import matched_count
from terminator.config.schema import MetricDefinition


def _pct(count: int, total: int) -> float:
    return round(count / total * 100, 2) if total else 0


class Module:
    module = "topic_coverage"
    PARAM_KEYS = ("display_top_n", "emerging_top_n", "emerge_min")

    def build_query(self, definition: MetricDefinition, context: dict[str, Any]) -> None:
        return None

    def normalize(self, definition: MetricDefinition, response: dict[str, Any], context: dict[str, Any]) -> dict[str, Any]:
        facts = context["metric_inputs"]["facts"]
        total = facts["sample_size"]
        covered = sum(item["count"] for item in facts["ranked"][:definition.int_param("display_top_n", default=15)])
        matched = matched_count(facts)
        counts = facts["label_counts"]
        names = label_map(context, "coverage_rows")
        pending = label_map(context, "pending")
        minimum = definition.int_param("emerge_min", default=20)
        return {
            "id": definition.id,
            "sample_size": total,
            "covered_count": covered,
            "top_coverage": [
                {"name": names.get("hit", ""), "count": covered, "share_pct": _pct(covered, total)},
                {"name": names.get("miss", ""), "count": total - covered, "share_pct": _pct(total - covered, total)},
            ],
            "label_coverage": {
                "sample_size": total,
                "matched_count": matched,
                "matched_pct": _pct(matched, total),
                "fallback_counts": {label: counts.get(label, 0) for label in facts["fallback_labels"]},
                "missing_count": counts.get("", 0),
            },
            "emerging": [
                {**row, "merge_hint": pending.get("new_theme" if row["count"] >= minimum else "merge_into", "")}
                for row in facts["emerging"][:definition.int_param("emerging_top_n", default=10)]
            ],
        }
