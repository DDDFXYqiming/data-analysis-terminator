from __future__ import annotations
from typing import Any
from terminator.config.schema import MetricDefinition
from terminator.logger import get_logger
logger = get_logger()


class Module:
    module = "checklist"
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
        checklist = self._llm_checklist(top_labels, definition.params)
        return {"id": definition.id, "top_labels": top_labels, "checklist": checklist}

    def _llm_checklist(self, top_labels: list[dict], params: dict) -> str:
        from terminator.llm_client import get_llm_client
        llm = get_llm_client()
        if not llm.is_available:
            raise RuntimeError("LLM not available for checklist")
        labels_str = "、".join(f"{l['label']}({l['count']}件)" for l in top_labels[:5])

        template = str(params.get("prompt") or "").strip()
        if template:
            prompt = template.replace("{labels}", labels_str).replace("{payload}", labels_str)
        else:
            prompt = (
                f'基于下面的问题标签数据（标签名+件数），生成一份核对清单。\n'
                f'数据：{labels_str}\n'
                f'直接输出markdown表格4列(问题类型|表现说明|建议措施|占比)，3-5行，附1句核心发现。\n'
                f'「表现说明」列要描述该问题在这份数据里的具体形态，不要泛泛而谈。\n'
                f"核心发现以'**核心发现：**'开头。\n"
                f'禁止使用代码块包裹标记（不要用```），直接输出纯markdown文本。'
            )
        return llm.chat(prompt)

