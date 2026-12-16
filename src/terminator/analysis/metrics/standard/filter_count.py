from __future__ import annotations
from typing import Any
from terminator.config.schema import MetricDefinition


class Module:
    module = "filter_count"
    PARAM_KEYS = (
        "field",
        "operator",
        "range",
        "value",
    )

    PARAM_SCHEMA = {
        "field": {"type": "string", "desc": "用于判断是否有值的字段", "required": True},
        "operator": {
            "type": "enum", "desc": "统计方式",
            "options": ["missing", "exists", "term", "range"],
            "formOptions": ["missing", "exists"],
            "default": "missing",
        },
        "range": {"type": "object", "desc": "范围条件", "formOmit": "表单仅统计缺失或有值；范围条件用对话配置"},
        "value": {"type": "any", "desc": "精确匹配值", "formOmit": "精确匹配用对话配置"},
    }

    def build_query(self, definition: MetricDefinition, context: dict[str, Any]) -> dict[str, Any]:
        field = str(definition.params.get("field", ""))
        operator = str(definition.params.get("operator", "missing"))

        if operator == "exists":
            filter_body = {"exists": {"field": field}}
        elif operator == "missing":
            filter_body = {"bool": {"must_not": {"exists": {"field": field}}}}
        elif operator == "term":
            value = definition.params.get("value")
            filter_body = {"term": {field: value}}
        elif operator == "range":
            range_def = definition.params.get("range", {})
            filter_body = {"range": {field: range_def}}
        else:
            filter_body = {"match_all": {}}

        return {
            "size": 0,
            "track_total_hits": True,
            "query": dict(context.get("query") or {"match_all": {}}),
            "aggs": {definition.id: {"filter": filter_body}},
        }

    def normalize(self, definition: MetricDefinition, response: dict[str, Any], context: dict[str, Any]) -> dict[str, Any]:
        aggs = response.get("aggregations", {})
        doc_count = aggs.get(definition.id, {}).get("doc_count", 0)
        total = response.get("hits", {}).get("total")
        total = total.get("value") if isinstance(total, dict) else total
        result = {"id": definition.id, "doc_count": doc_count, "value": doc_count}
        if total:
            result["total"] = total
            result["share_pct"] = round(doc_count / total * 100, 2)
        return result

