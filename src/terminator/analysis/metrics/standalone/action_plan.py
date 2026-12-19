from __future__ import annotations

import re

from typing import Any

from terminator.analysis.metrics.standalone import governance_actions as governance
from terminator.config.schema import MetricDefinition

_PLACEHOLDER = re.compile(r"\{([A-Za-z0-9_.]+)\}")


def _value(data: Any, key: str) -> Any:
    current = data
    for part in key.split("."):
        if isinstance(current, dict):
            current = current.get(part)
        elif isinstance(current, (list, tuple)) and part.isdigit():
            index = int(part)
            current = current[index] if index < len(current) else None
        else:
            return None
    return current


def _text(template: str, data: Any) -> str:
    def replace(match: Any) -> str:
        value = _value(data, match.group(1))
        if value is None or value == "":
            return "—"
        if isinstance(value, bool):
            return str(value)
        if isinstance(value, int):
            return "{:,}".format(value)
        if isinstance(value, float):
            return "%.2f" % value
        return str(value)

    return _PLACEHOLDER.sub(replace, template)


class Module:
    module = "action_plan"
    PARAM_SCHEMA = {"rows": {"type": "array", "desc": "沿用现有动作文案行"}, **governance.PARAMS}
    PARAM_KEYS = tuple(PARAM_SCHEMA)
    ANALYSIS_NEEDS_CONTEXT = True
    EXACT_RESULT_VALUES = True

    def build_analysis(self, definition: MetricDefinition, context: dict[str, Any]):
        if not governance.configured(definition.params):
            if (context.get("data_profile") or {}).get("engine") == "duckdb":
                raise ValueError("旧动作文案模板需要原来源；本地计算请配置治理动作")
            return None
        if definition.inputs:
            raise ValueError("动作联合覆盖必须从同一份真实数据计算，不能使用截断的上游结果")
        return governance.analysis(governance.configuration(definition.params))

    def build_query(self, definition: MetricDefinition, context: dict[str, Any]) -> None:
        return None

    def normalize(self, definition: MetricDefinition, response: dict[str, Any], context: dict[str, Any]) -> dict[str, Any]:
        if governance.configured(definition.params):
            return governance.normalize(response, governance.configuration(definition.params))
        inputs = context.get("metric_inputs") or {}
        rows = []
        for item in definition.params.get("rows") or []:
            source = str(item.get("source") or "")
            base = inputs.get(source) or {}
            cells = {key: _text(str(value), base) for key, value in (item.get("cells") or {}).items()}
            rows.append({"name": str(item.get("name") or ""), "source": source, **cells})
        return {"id": definition.id, "rows": rows, "row_count": len(rows)}
