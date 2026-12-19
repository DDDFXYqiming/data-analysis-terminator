"""Narrow edits of an existing metric: preserve its identity and untouched options."""
from __future__ import annotations

import json
import re
from collections.abc import Mapping


class MetricEditConflict(ValueError):
    """A form referred to an older metric definition."""


def verify_expected_metric(expected: str, existing: dict | None, metric_id: str, module: str) -> dict:
    try:
        previous = json.loads(expected)
    except (ValueError, RecursionError) as exc:
        raise ValueError("指标原状态不可读取，请刷新编辑器") from exc
    if (not isinstance(previous, dict) or existing is None or previous != existing or
            existing.get("id") != metric_id or existing.get("module") != module):
        raise MetricEditConflict("已有指标发生变化，请重新打开后再编辑")
    return existing


def merge_metric_params(existing: Mapping, params: Mapping, removed: list[str], allowed: set[str]) -> dict:
    """Overlay explicitly edited parameters only, even when old configs contain extra keys."""
    reserved = {"id", "module", "inputs"}
    invalid = (set(params) | set(removed)) - (allowed - reserved)
    if invalid or set(removed) & params.keys():
        raise ValueError("不能更改指标身份、未声明的参数或同时设置并清除同一参数")
    return {**{key: value for key, value in existing.items() if key not in removed}, **params}


def input_metrics(item: Mapping) -> set[str]:
    values = item.get("inputs")
    return {value for value in values.values() if isinstance(value, str)} if isinstance(values, dict) else set()


def affected_ids(metrics: Mapping[str, dict], target: str) -> set[str]:
    result = {target}
    while True:
        discovered = {metric_id for metric_id, item in metrics.items() if metric_id not in result and input_metrics(item) & result}
        if not discovered:
            return result
        result.update(discovered)


def validate_metric_edit(metrics: list[dict], definition: dict) -> None:
    """Run the catalogue's existing result contracts only for this edit and its downstream."""
    from terminator.analysis.metrics.result_contract import validate_links

    target = definition["id"]
    items = {item["id"]: item for item in metrics if item.get("id")}
    items[target] = definition
    checked: set[str] = set()
    active: set[str] = set()
    todo: list[tuple[str, bool]] = [(target, False)]
    while todo:
        metric_id, complete = todo.pop()
        if complete:
            checked.add(metric_id)
            active.remove(metric_id)
        elif metric_id in active:
            raise ValueError("指标依赖成环，未保存")
        elif metric_id not in checked:
            if metric_id not in items:
                raise ValueError(f"找不到上游指标：{metric_id}")
            active.add(metric_id)
            todo.append((metric_id, True))
            todo.extend((item, False) for item in input_metrics(items[metric_id]))
    try:
        validate_links([items[metric_id] for metric_id in sorted(affected_ids(items, target))], items)
    except ValueError as exc:
        raise ValueError(f"此改动与已有引用不兼容：{exc}") from exc


def validate_summary_inputs(inputs):
    if (not inputs or len(inputs) > 100 or any(
            not alias.strip() or len(alias) > 100 or alias in {"__proto__", "prototype", "constructor"}
            or not value.strip() for alias, value in inputs.items())):
        raise ValueError("章节摘要须绑定 1 至 100 个有效的上游别名与指标")


def validate_summary_picks(pick, inputs):
    if (not isinstance(pick, dict) or len(pick) > 100 or pick.keys() - inputs.keys()
            or any(not isinstance(paths, list) or len(paths) > 100 or any(
                not isinstance(path, str) or not 0 < len(path) <= 128
                or not re.fullmatch(r"[\w-]+(?:\.[\w-]+)*", path) for path in paths
            ) for paths in pick.values())):
        raise ValueError("请从已绑定的上游指标选择字段，每条路径只能含字段名与点")


def chapter_summary_params(params, inputs):
    """Validate the editor's pick map, preserving the stored YAML object format."""
    params = dict(params)
    prompt = params.get("prompt")
    if "prompt" in params and (not isinstance(prompt, str) or not prompt.strip() or len(prompt) > 20000):
        raise ValueError("章节摘要提示词须为 1–20000 字")
    digits = params.get("narrative_digits")
    if "narrative_digits" in params and (type(digits) is not int or not 0 <= digits <= 6):
        raise ValueError("摘要小数位须为 0 至 6")
    if "pick" not in params:
        return params
    raw = params["pick"]
    try:
        pick = json.loads(raw) if isinstance(raw, str) and len(raw) <= 20000 else None
    except (ValueError, RecursionError) as exc:
        raise ValueError("章节摘要取数字段不是有效映射") from exc
    validate_summary_picks(pick, inputs)
    params["pick"] = {name: list(dict.fromkeys(paths)) for name, paths in pick.items() if paths}
    return params
