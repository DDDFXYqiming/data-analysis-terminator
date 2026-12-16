from __future__ import annotations

import json
from typing import Any

from terminator.analysis.metrics.standalone.topic_facts import matched_count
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
            logger.warning("theme meaning LLM failed: %s", type(exc).__name__)
            continue
        requested = {item["theme"] for item in payload}
        for line in (text or "").replace("```", "").replace("｜", "|").splitlines():
            line = line.strip().strip("|")
            if "|" not in line or "---" in line:
                continue
            cells = [cell.strip() for cell in line.split("|")]
            if len(cells) >= 2 and cells[0] in requested and cells[0] != "主题":
                mapping[cells[0]] = cells[1]
    return mapping


def topic_meanings(
    definition: MetricDefinition, rows: list[dict[str, Any]], context: dict[str, Any], source: str,
) -> tuple[dict[str, str], dict[str, Any]]:
    existing = (context.get("data_profile") or {}).get("theme_meanings") or {}
    meanings = {k: v for k, v in existing.items() if isinstance(v, str) and v.strip() not in ("", "—", "-")}
    prompt = definition.text_param("meaning_prompt").strip()
    if not prompt or context.get("skip_llm"):
        return meanings, {}
    meanings = _meanings(prompt, rows, meanings)
    missing = {row["problem"] for row in rows if str(meanings.get(row["problem"]) or "").strip() in ("", "—", "-")}
    if not missing:
        return meanings, {}
    for key in missing:
        meanings.pop(key, None)
    notice = "模型未生成，含义待补" if get_llm_client().is_available else "模型不可用，含义待补"
    return meanings, {"_column_placeholders": {source: {"meaning": notice}}}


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
        matched = matched_count(facts)
        issues = facts["ranked"][:definition.int_param("top_n", default=15)]
        meanings, placeholders = topic_meanings(definition, issues, context, "themes")
        per_topic = definition.int_param("composition_per_topic", default=3)
        composition = [row for item in issues for row in facts["composition"][item["problem"]][:per_topic]]
        return {
            "id": definition.id,
            **placeholders,
            "issues": issues,
            "themes": [
                {"theme": row["problem"], "count": row["count"], "share_pct": row["share_pct"],
                 "share_hit_pct": round(row["count"] / matched * 100, 2) if matched else 0,
                 "business_object": row["business_object"], "example": row["example"],
                 "meaning": meanings.get(row["problem"], "")}
                for row in issues
            ],
            "composition": composition[:definition.int_param("composition_limit", default=20)],
            "causes": [{"problem": item["problem"], **assessment[item["problem"]]} for item in issues],
        }
