from __future__ import annotations

import json
from typing import Any

from terminator.analysis.metrics.standalone._record_scan import labels
from terminator.config.schema import MetricDefinition
from terminator.llm_client import get_llm_client
from terminator.logger import get_logger

logger = get_logger()


def _parse(text: str) -> dict[str, list[str]]:
    raw = text.strip()
    if raw.startswith("```"):
        raw = raw.split("\n", 1)[-1]
    entries = {}
    for line in raw.replace("```", "").splitlines():
        line = line.strip().replace("｜", "|")
        if not line.startswith("|") or set(line) <= {"|", "-", ":", " "}:
            continue
        cells = [cell.strip() for cell in line.strip("|").split("|")]
        if len(cells) >= 5 and cells[0] not in {"问题", "问题描述"}:
            entries[cells[0]] = cells[1:6]
    return entries


def _annotation(cells: list[str], marks: dict[str, Any]) -> dict[str, str]:
    category, analysis, action, benefit, owner = (cells + [""] * 5)[:5]
    pending = marks.get("pending") or {}
    cause = next((str(tag) for tag in marks.get("cause_tags") or [] if str(tag) in category), "")
    actions = [str(tag) for tag in marks.get("action_tags") or [] if str(tag) in action]
    return {
        "cause_category": cause or pending.get("cause", ""),
        "cause_analysis": analysis[:120] or pending.get("analysis", ""),
        "action": "、".join(actions) or pending.get("action", ""),
        "benefit": benefit[:60],
        "owner": owner[:40],
    }


class Module:
    module = "topic_assessment"
    # 在 normalize 里同步调 llm.chat()，不能算进 preview 的串行路径
    REQUIRES_LLM = True
    PARAM_KEYS = ("evidence_limit", "prompt")

    def build_query(self, definition: MetricDefinition, context: dict[str, Any]) -> None:
        return None

    def normalize(self, definition: MetricDefinition, response: dict[str, Any], context: dict[str, Any]) -> dict[str, Any]:
        ranked = context["metric_inputs"]["facts"]["ranked"]
        evidence = ranked[:definition.int_param("evidence_limit", default=15)]
        marks = labels(context)
        template = definition.text_param("prompt")
        generated: dict[str, list[str]] = {}
        llm = get_llm_client()
        if evidence and template and llm.is_available:
            payload = [{"problem": item["problem"], "category": item["category"], "object": item["business_object"],
                        "count": item["count"], "example": item["example"]} for item in evidence]
            try:
                generated = _parse(llm.chat(template.replace("{payload}", json.dumps(payload, ensure_ascii=False))))
            except Exception as exc:
                logger.warning("theme assessment LLM failed: %s", exc)
        eligible = {row["problem"] for row in evidence}
        return {
            "id": definition.id,
            "by_problem": {
                row["problem"]: _annotation(generated.get(row["problem"], []) if row["problem"] in eligible else [], marks)
                for row in ranked
            },
        }
