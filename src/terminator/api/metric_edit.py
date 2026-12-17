"""Narrow edits of an existing metric: preserve its identity and untouched options."""
from __future__ import annotations

import json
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
