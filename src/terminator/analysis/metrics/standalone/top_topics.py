from __future__ import annotations

import json
from typing import Any

from terminator.config.schema import MetricDefinition
from terminator.llm_client import get_llm_client
from terminator.logger import get_logger

logger = get_logger()


def _meanings(template: str, rows: list[dict[str, Any]], overrides: dict[str, str] | None = None) -> dict[str, str]:
    mapping = dict(overrides or {})
    rows = [row for row in rows if str(row.get("problem") or row.get("theme") or "") not in mapping]
    if not rows or not template:
        return mapping
    llm = get_llm_client()
    if not llm.is_available:
        return mapping
    for start in range(0, len(rows), 20):
        batch = rows[start:start + 20]
        payload = []
        for row in batch:
            item = {"theme": row.get("problem") or row.get("theme"), "object": row.get("business_object", "")}
            if "sample" in row:
                item["example"] = str(row["sample"])[:60]
            payload.append(item)
        try:
            text = llm.chat(template.replace("{payload}", json.dumps(payload, ensure_ascii=False)))
        except Exception as exc:
            logger.warning("theme meaning LLM failed: %s", exc)
            continue
        for line in text.replace("```", "").replace("｜", "|").splitlines():
            line = line.strip().strip("|")
            if "|" not in line or "---" in line:
                continue
            cells = [cell.strip() for cell in line.split("|")]
            if len(cells) >= 2 and cells[0] and cells[0] != "主题":
                mapping[cells[0]] = cells[1]
    return mapping


class Module:
    module = "top_topics"
    # 在 normalize 里同步调 llm.chat()，不能算进 preview 的串行路径
    REQUIRES_LLM = True
    PARAM_KEYS = ("top_n", "composition_per_topic", "composition_limit", "meaning_prompt")

    def build_query(self, definition: MetricDefinition, context: dict[str, Any]) -> None:
        return None

    def normalize(self, definition: MetricDefinition, response: dict[str, Any], context: dict[str, Any]) -> dict[str, Any]:
        inputs = context["metric_inputs"]
        facts = inputs["facts"]
        assessment = inputs["assessment"]["by_problem"]
        issues = facts["ranked"][:definition.int_param("top_n", default=15)]
        meanings = _meanings(definition.text_param("meaning_prompt"), issues)
        per_topic = definition.int_param("composition_per_topic", default=3)
        composition = [row for item in issues for row in facts["composition"][item["problem"]][:per_topic]]
        return {
            "id": definition.id,
            "issues": issues,
            "themes": [
                {"theme": row["problem"], "count": row["count"], "share_pct": row["share_pct"],
                 "business_object": row["business_object"], "example": row["example"],
                 "meaning": meanings.get(row["problem"], "")}
                for row in issues
            ],
            "composition": composition[:definition.int_param("composition_limit", default=20)],
            "causes": [{"problem": item["problem"], **assessment[item["problem"]]} for item in issues],
        }
