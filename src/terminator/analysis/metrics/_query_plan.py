from __future__ import annotations

from typing import Any

from terminator.config.schema import MetricDefinition
from terminator.analysis.metrics._registry import metric_module


def build_metric_definitions(metrics_config: list[dict]) -> dict[str, MetricDefinition]:
    defs: dict[str, MetricDefinition] = {}
    for m in metrics_config:
        defs[m["id"]] = MetricDefinition(
            id=m["id"],
            module=m["module"],
            params={k: v for k, v in m.items() if k not in ("id", "module", "inputs")},
            inputs=dict(m.get("inputs") or {}),
        )
    return defs


def order_metric_dependencies(
    metric_ids: tuple[str, ...], definitions: dict[str, MetricDefinition],
) -> tuple[str, ...]:
    ordered: dict[str, None] = {}
    active: dict[str, None] = {}

    def visit(mid: str) -> None:
        if mid in ordered:
            return
        if mid in active:
            raise ValueError("Metric dependency cycle: " + " -> ".join((*active, mid)))
        if mid not in definitions:
            raise ValueError("Unknown required metric: " + " -> ".join((*active, mid)))
        active[mid] = None
        for dependency in definitions[mid].inputs.values():
            visit(dependency)
        del active[mid]
        ordered[mid] = None

    for mid in metric_ids:
        visit(mid)
    return tuple(ordered)


def required_definitions(
    metric_ids: tuple[str, ...], metrics_config: list[dict],
) -> dict[str, MetricDefinition]:
    definitions = build_metric_definitions(metrics_config)
    if len(definitions) != len(metrics_config):
        raise ValueError("Duplicate metric IDs in metrics profile")
    return {mid: definitions[mid] for mid in order_metric_dependencies(metric_ids, definitions)}


def is_standalone(query: dict[str, Any]) -> bool:
    if query.get("__standalone__"):
        return True
    return int(query.get("size", 0) or 0) > 0 and "aggs" not in query


def build_metric_query_plan(
    metric_ids: tuple[str, ...],
    metrics_config: list[dict],
    context: dict[str, Any],
    metric_defs: dict[str, MetricDefinition] | None = None,
) -> dict[str, Any]:
    if metric_defs is None:
        metric_defs = build_metric_definitions(metrics_config)

    merged_aggs: dict[str, Any] = {}
    track_total = False

    for mid in metric_ids:
        if mid not in metric_defs:
            continue
        defn = metric_defs[mid]
        mod = metric_module(defn.module)
        if hasattr(mod, "build_analysis"):
            raise ValueError("通用聚合请用 execute_metrics 执行，不能合并到旧版 ES 查询")
        query = mod.build_query(defn, context)

        if query is None or is_standalone(query):
            continue

        if query.get("track_total_hits"):
            track_total = True
        merged_aggs.update(query.get("aggs", {}))

    plan = {
        "size": 0,
        "query": dict(context.get("query") or {"match_all": {}}),
        "aggs": merged_aggs,
    }
    if track_total:
        plan["track_total_hits"] = True

    return plan

