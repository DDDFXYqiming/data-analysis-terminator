from __future__ import annotations

from typing import Any

from terminator.analysis.metrics.standalone._record_scan import label_map
from terminator.config.schema import MetricDefinition


class Module:
    module = "issue_summary"
    PARAM_KEYS = ("candidate_top_n", "history_map")

    def build_query(self, definition: MetricDefinition, context: dict[str, Any]) -> None:
        return None

    def normalize(self, definition: MetricDefinition, response: dict[str, Any], context: dict[str, Any]) -> dict[str, Any]:
        inputs = context["metric_inputs"]
        facts = inputs["facts"]
        ranked = facts["ranked"][:definition.int_param("candidate_top_n", default=15)]
        history_map = definition.map_param("history_map")
        pending = label_map(context, "pending")
        issues = []
        for row in ranked:
            history = history_map.get(row["problem"]) or {}
            issues.append({
                **row,
                "periodic": history.get("periodic") or pending.get("periodic", ""),
                "history_years": history.get("years") or "",
                "history_resolved": history.get("resolved") or (pending.get("unresolved") or ""),
                "current_status": pending.get("status", ""),
            })
        assessment = inputs["assessment"]["by_problem"]
        return {
            "id": definition.id,
            "issues": issues,
            "governance": [{**row, **assessment[row["problem"]]} for row in issues],
            "sample_size": facts["sample_size"],
            "covered_count": sum(row["count"] for row in issues),
            "over24_count": facts["over24_count"],
        }
