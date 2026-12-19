"""A model-free view of the chapter input shape, not a copy of the prompt payload."""
from __future__ import annotations

from math import isfinite

from terminator.analysis.metrics.execution import execute_metrics
from terminator.analysis.metrics.result_contract import describe
from terminator.analysis.metrics.standalone.chapter_summary import (
    Module,
    _compact,
    _options,
    choose_fields,
)
from terminator.analysis.portable.derived import check_inputs
from terminator.config.schema import MetricDefinition
from terminator.llm_client import preview_inference
from terminator.logger import get_logger

logger = get_logger()
# These schema keys are aggregate facts or denominators, never IDs or sample columns.
_PUBLIC_TOTALS = frozenset({
    "total", "sample_size", "index_total", "hit_total", "matched_count", "matched_pct",
    "covered_count", "display_covered_count", "display_top_n", "share_all_pct", "share_hit_pct",
    "label_coverage.sample_size", "label_coverage.matched_count", "label_coverage.matched_pct",
    "label_coverage.missing_count",
})


def _field_preview(result, path, definition, alias):
    selected = choose_fields(result, [path])
    value = result.get(path)
    if path not in result:
        value = result
        for key in path.split("."):
            value = value.get(key) if isinstance(value, dict) else None
    if not selected:
        return {"field": path, "kind": "missing"}
    if value is None or value == [] or value == {} or value == "":
        return {"field": path, "kind": "empty"}
    if not _compact(selected, opts=_options(definition, alias)):
        return {"field": path, "kind": "excluded"}

    entry = {"field": path, "kind": "hidden"}
    if isinstance(value, (list, tuple)):
        entry.update(kind="rows", count=len(value))
    elif path in _PUBLIC_TOTALS and type(value) in (float, int) and isfinite(value):
        entry.update(kind="aggregate", value=value)
    return entry


def preview_summary_inputs(target, upstream, es, context, on_progress, optional_model_ids):
    definition = MetricDefinition(
        id=target["id"], module=target["module"], inputs=target.get("inputs") or {},
        params={k: v for k, v in target.items() if k not in ("id", "module", "inputs")},
    )
    with preview_inference(False) as warnings:
        results = execute_metrics(
            es, tuple(dict.fromkeys(definition.inputs.values())), upstream, context,
            skip_llm=True, on_progress=on_progress,
        ) if definition.inputs else {}
        if warnings or any(not isinstance(v, dict) or v.get("_error") for v in results.values()):
            raise ValueError("上游没有可核对的真实结果")

    inputs = {alias: results[mid] for alias, mid in definition.inputs.items()}
    check_inputs(definition, inputs)
    payload, numbers, period, period_kind, coverage, *_ = Module().collect_facts(definition, inputs, context)
    picks = definition.map_param("pick")
    defs = {item["id"]: item for item in upstream}
    sources = []
    for alias, mid in definition.inputs.items():
        item = defs[mid]
        result = inputs[alias]
        paths = picks.get(alias)
        selected = isinstance(paths, list) and bool(paths)
        declared = describe(item["module"], item, result)
        if not selected:
            paths = list(dict.fromkeys([*declared["scalars"], *declared["rowSets"]]))
        sources.append({
            "alias": alias, "metric": mid, "scope": "all" if item.get("scope") == "all" else "configured",
            "selection": "picked" if selected else "legacy",
            "included": alias in payload,
            **({"coverage": coverage[alias]} if alias in coverage else {}),
            "fields": [_field_preview(result, path, definition, alias) for path in paths[:100]],
        })
    logger.info("Summary input preview metric=%s sources=%d period_kind=%s (no model)",
                definition.id, len(sources), period_kind)
    return {"summaryInputs": True, "sources": sources, "period": period, "periodKind": period_kind,
            "numbers": numbers, "minimum": definition.int_param("min_numbers", default=6),
            "skippedEnhancements": sorted(optional_model_ids)}
