from __future__ import annotations
from typing import Any
from terminator.config.schema import MetricDefinition
from terminator.logger import get_logger
logger = get_logger()


class Module:
    module = "root_causes"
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
        top_labels = [{"label": b.get("key", ""), "count": b.get("doc_count", 0)} for b in buckets[:5]]
        root_causes = self._llm_root_causes(top_labels, definition.params)
        return {"id": definition.id, "top_labels": top_labels, "root_causes": root_causes}

    def _llm_root_causes(self, top_labels: list[dict], params: dict) -> str:
        from terminator.llm_client import get_llm_client
        llm = get_llm_client()
        if not llm.is_available:
            raise RuntimeError("LLM not available for root_causes")
        labels_str = "、".join(f"{l['label']}({l['count']}件)" for l in top_labels[:5])
        template = str(params.get("prompt") or "概括以下标签的分布，区分可观察现象和待验证的原因。\n{labels}")
        prompt = template.replace("{labels}", labels_str).replace("{payload}", labels_str)
        return llm.chat(prompt)

