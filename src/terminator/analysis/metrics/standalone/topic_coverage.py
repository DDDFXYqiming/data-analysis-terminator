from __future__ import annotations

from typing import Any

from terminator.analysis.metrics.standalone._record_scan import label_map
from terminator.analysis.metrics.standalone.topic_facts import matched_count
from terminator.config.schema import MetricDefinition


def _pct(count: int, total: int) -> float:
    return round(count / total * 100, 2) if total else 0


def _label_rows(total: int, matched: int, counts: dict[str, int], fallback: list[str]) -> list[dict[str, Any]]:
    def row(name, count, state):
        return {"name": name, "count": count, "share_pct": _pct(count, total) if total else None, "state": state}

    missing = counts.get("", 0)
    fallback = list(dict.fromkeys(label for label in fallback if label))
    rest = total - matched - missing - sum(counts.get(label, 0) for label in fallback)
    if rest < 0 or not 0 <= matched <= total:
        # Inconsistent upstream results cannot prove a partition.
        return []
    rows = [row("已命中", matched, "matched")]
    rows.extend(row(label, counts.get(label, 0), "unmatched") for label in fallback)
    if rest:
        rows.append(row("其他未命中（未细分）", rest, "unclassified"))
    rows.append(row("空", missing, "missing"))
    return rows


class Module:
    module = "topic_coverage"
    PARAM_KEYS = ("display_top_n", "emerging_top_n", "emerge_min")

    def build_query(self, definition: MetricDefinition, context: dict[str, Any]) -> None:
        return None

    def normalize(self, definition: MetricDefinition, response: dict[str, Any], context: dict[str, Any]) -> dict[str, Any]:
        facts = context["metric_inputs"]["facts"]
        total = facts["sample_size"]
        top_n = max(0, definition.int_param("display_top_n", default=15))
        covered = sum(item["count"] for item in facts["ranked"][:top_n])
        matched = matched_count(facts)
        counts = facts["label_counts"]
        names = label_map(context, "coverage_rows")
        fallback = facts["fallback_labels"]
        pending = label_map(context, "pending")
        minimum = definition.int_param("emerge_min", default=20)
        return {
            "id": definition.id,
            "sample_size": total,
            # The historical scalar and row keys remain numeric TOP N, never real tag coverage.
            "covered_count": covered,
            "display_covered_count": covered,
            "display_top_n": top_n,
            "top_coverage": [
                {"name": names.get("top_hit") or f"前 {top_n} 个主题合计", "count": covered, "share_pct": _pct(covered, total)},
                {"name": names.get("top_other") or "其余记录（含已命中长尾）", "count": total - covered, "share_pct": _pct(total - covered, total)},
            ],
            "label_coverage": {
                "sample_size": total,
                "matched_count": matched,
                "matched_pct": _pct(matched, total),
                "fallback_counts": {label: counts.get(label, 0) for label in fallback},
                "missing_count": counts.get("", 0),
                "rows": _label_rows(total, matched, counts, fallback),
            },
            "emerging": [
                {**row, "merge_hint": pending.get("new_theme" if row["count"] >= minimum else "merge_into", "")}
                for row in facts["emerging"][:definition.int_param("emerging_top_n", default=10)]
            ],
        }
