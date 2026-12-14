from __future__ import annotations

from typing import Any


def category_filters(params: dict[str, Any], labels: bool = False) -> dict:
    field = params.get("category_field", "category")
    result = {}
    for group in ("target", "reference"):
        value = params.get(f"{group}_value", group)
        result[group] = {"filter": {"term": {field: value}}}
        if labels:
            result[group]["aggs"] = {
                "labels": {"terms": {"field": params.get("label_field", "label"), "size": 8}}
            }
    return result


def category_counts(bucket: dict) -> dict[str, int]:
    return {k: bucket.get(k, {}).get("doc_count", 0) for k in ("target", "reference")}
