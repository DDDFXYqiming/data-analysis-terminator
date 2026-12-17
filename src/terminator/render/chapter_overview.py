"""Shared chapter-overview references. Resolve only explicit scalar metric results."""
from __future__ import annotations

import re
from math import isfinite

_REF = re.compile(r"\{([A-Za-z_][A-Za-z0-9_-]*)\.([A-Za-z_][A-Za-z0-9_-]*)\}")


def overview_metric_ids(text: object) -> tuple[str, ...]:
    return tuple(dict.fromkeys(m[1] for m in _REF.finditer(text))) if isinstance(text, str) else ()


def overview_values(results: dict) -> dict[str, dict[str, str]]:
    values = {}
    for metric, result in results.items():
        if not isinstance(result, dict):
            continue
        fields = {}
        for key, value in result.items():
            if not isinstance(key, str) or key.startswith("_"):
                continue
            if isinstance(value, bool):
                fields[key] = "是" if value else "否"
            elif isinstance(value, int):
                fields[key] = f"{value:,}"
            elif isinstance(value, float) and isfinite(value):
                fields[key] = f"{value:,.12g}"
        if fields:
            values[metric] = fields
    return values


def render_chapter_overview(text: object, report_data: dict) -> str:
    if not isinstance(text, str) or not text.strip():
        return ""
    from terminator.render.renderers_core import _find_metric_result

    metric_results = {name: _find_metric_result(report_data, name) for name in overview_metric_ids(text)}
    values = overview_values(metric_results)
    return _REF.sub(lambda m: values.get(m[1], {}).get(m[2], "待核对"), text.strip())
