from __future__ import annotations
import json, re
from typing import Any
from terminator.config.schema import MetricDefinition
from terminator.logger import get_logger
logger = get_logger()


class Module:
    module = "suggestions"
    # 在 normalize 里同步调 llm.chat()，不能算进 preview 的串行路径
    REQUIRES_LLM = True
    PARAM_KEYS = (
        "label_field",
        "prompt",
    )

    def build_query(self, definition: MetricDefinition, context: dict[str, Any]) -> dict[str, Any]:
        label_field = str(definition.params.get("label_field", "label"))
        return {
            "size": 0,
            "query": dict(context.get("query") or {"match_all": {}}),
            "aggs": {definition.id: {"terms": {"field": label_field, "size": 10}}},
        }

    def normalize(self, definition: MetricDefinition, response: dict[str, Any], context: dict[str, Any]) -> dict[str, Any]:
        aggs = response.get("aggregations", {})
        buckets = aggs.get(definition.id, {}).get("buckets", [])
        top_labels = [{"label": b.get("key", ""), "count": b.get("doc_count", 0)} for b in buckets[:10]]
        suggestions_text = self._llm_suggestions(top_labels, definition.params)
        suggestions_items = []
        try:
            suggestions_items = json.loads(suggestions_text)
        except json.JSONDecodeError:
            pass
        return {"id": definition.id, "top_labels": top_labels,
                "suggestions": suggestions_text,
                "suggestions_items": suggestions_items}

    def _llm_suggestions(self, top_labels: list[dict], params: dict) -> str:
        from terminator.llm_client import get_llm_client
        llm = get_llm_client()
        if not llm.is_available:
            raise RuntimeError("LLM not available for suggestions")
        labels_str = "、".join(f"{item['label']}({item['count']})" for item in top_labels[:5])
        template = str(params.get("prompt") or (
            "结合所给标签和频次提出改进建议，只输出 JSON 数组。每项包括建议方向、优先级、具体举措、建议来源、预期效果。\n{labels}"
        ))
        prompt = template.replace("{labels}", labels_str).replace("{payload}", labels_str)
        text = llm.chat(prompt)
        raw = text.strip()
        json_match = re.search(r'```(?:json)?\s*(\[[\s\S]*?\])\s*```', raw)
        if json_match:
            raw = json_match.group(1).strip()
        elif raw.startswith('['):
            pass
        else:
            arr_match = re.search(r'\[[\s\S]*\]', raw)
            if arr_match:
                raw = arr_match.group(0)
        return raw.strip()

