from __future__ import annotations

from collections import Counter
from typing import Any

from terminator.config.schema import MetricDefinition


class Module:
    module = "subcategory_objects"
    PARAM_KEYS = ("unit_text", "exclude_objects", "objects_per_row")

    def build_query(self, definition: MetricDefinition, context: dict[str, Any]) -> None:
        return None

    def normalize(self, definition: MetricDefinition, response: dict[str, Any], context: dict[str, Any]) -> dict[str, Any]:
        unit = definition.text_param("unit_text", default="条")
        inputs = context["metric_inputs"]
        upstream = inputs.get("l2") or {}
        facts = inputs.get("facts") or {}
        per_row = definition.int_param("objects_per_row", default=3)
        excluded = set(definition.text_list_param("exclude_objects"))
        counters: dict[tuple[str, str], Counter[str]] = {}
        for comp_rows in (facts.get("composition") or {}).values():
            for row in comp_rows:
                level2 = str(row.get("level2") or "")
                if not level2:
                    continue
                obj = str(row.get("business_object") or "")
                if not obj or obj in excluded:
                    continue
                key = (str(row.get("level1") or ""), level2)
                counters.setdefault(key, Counter())[obj] += int(row.get("count") or 0)
        rows: list[dict[str, Any]] = []
        for source in upstream.get("rows") or []:
            key = (str(source.get("level1") or ""), str(source.get("level2") or ""))
            counter = counters.get(key) or Counter()
            leading = counter.most_common(per_row)
            item = dict(source)
            item.update({
                "object_labels": "；".join(f"%s %s{unit}" % (name, "{:,}".format(count)) for name, count in leading),
                "object_first": leading[0][0] if leading else "",
                "object_count": len(counter),
            })
            rows.append(item)
        first = rows[0] if rows else {}
        return {
            "id": definition.id,
            "rows": rows,
            "level2_count": upstream.get("level2_count", len(rows)),
            "covered_count": upstream.get("covered_count", 0),
            "covered_share": upstream.get("covered_share", 0),
            "first_level2": first.get("level2", ""),
            "first_objects": first.get("object_labels", ""),
        }
