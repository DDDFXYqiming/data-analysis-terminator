"""A model-free view of the chapter input shape, not a copy of the prompt payload."""
from __future__ import annotations

import re
from itertools import islice
from math import isfinite

from terminator.analysis.metrics.execution import execute_metrics
from terminator.analysis.metrics.result_contract import describe
from terminator.analysis.metrics.standalone.chapter_summary import (
    Module,
    _compact,
    _options,
    _pick_rows,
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


_FILTERS = {"term", "terms", "range", "exists", "match", "match_phrase", "wildcard", "regexp", "prefix"}
_JOINS = {"filter", "must", "must_not", "should"}


def _field_names(names):
    return [name for name in names if isinstance(name, str) and re.fullmatch(r"[\w.\-]{1,128}", name)]


def _filter_rules(tree, join="filter", depth=0):
    if not isinstance(tree, dict) or depth > 12:
        return
    for op, node in tree.items():
        if op == "bool" and isinstance(node, dict):
            for key in sorted(_JOINS & node.keys()):
                children = node[key] if isinstance(node[key], list) else [node[key]]
                for child in children:
                    yield from _filter_rules(child, key, depth + 1)
        elif op in _FILTERS and isinstance(node, dict):
            fields = _field_names([node.get("field")]) if op == "exists" else _field_names(node.keys())
            for field in fields:
                if op == "range" and isinstance(node[field], dict):
                    bounds = [key for key in ("gt", "gte", "lt", "lte") if key in node[field]]
                    yield (join, "range:" + ",".join(bounds) if bounds else op, field)
                else:
                    yield (join, op, field)
        elif op not in {"match_all", "boost"}:
            yield (join, "advanced", "")


def _ranking_rules(aggs, buckets, depth=0):
    if not isinstance(aggs, dict) or depth > 8:
        return
    for name, agg in aggs.items():
        if not isinstance(agg, dict):
            continue
        terms = agg.get("terms")
        multi = agg.get("multi_terms")
        if isinstance(terms, dict) or isinstance(multi, dict):
            group = terms if isinstance(terms, dict) else multi
            raw_fields = [group.get("field")] if terms is group else [
                p.get("field") for p in group.get("terms", []) if isinstance(p, dict)
            ]
            data = buckets.get(name) if buckets is not None else None
            size = group.get("size", 10)
            rule = {"fields": _field_names(raw_fields), "limit": size if type(size) is int else None,
                    "includesOrExcludes": "include" in group or "exclude" in group, "depth": depth}
            if isinstance(data, dict):
                other, count_error = data.get("sum_other_doc_count"), data.get("doc_count_error_upper_bound")
                if type(other) is int:
                    rule["unlistedBucketDocuments"] = other
                if type(count_error) is int:
                    rule["countErrorBound"] = count_error
            yield rule
        if "filter" in agg:
            grouped_filter = list(dict.fromkeys(_filter_rules(agg["filter"])))[:20]
            if grouped_filter:
                yield {"filters": grouped_filter, "depth": depth}
        yield from _ranking_rules(agg.get("aggs"), None, depth + 1)


def _es_scope(body, response):
    # Read the executed search, not configured placeholders. No raw filter
    # values, scripts, index names or sample/aggregation keys leave this boundary.
    hits = response.get("hits", {}).get("total")
    total = hits.get("value") if isinstance(hits, dict) and hits.get("relation") == "eq" else hits
    return {
        "matchedDocuments": total if type(total) is int else None,
        "filters": list(dict.fromkeys(islice(_filter_rules(body.get("query")), 21)))[:20],
        "ranking": list(islice(_ranking_rules(
            body.get("aggs") or body.get("aggregations"), response.get("aggregations") or {},
        ), 20)),
    }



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
        picked, count = _pick_rows(list(value), path.count(".") + 1, _options(definition, alias))
        entry.update(kind="rows", count=count, summarySampled=len(picked))
    elif path in _PUBLIC_TOTALS and type(value) in (float, int) and isfinite(value):
        entry.update(kind="aggregate", value=value)
    return entry


def preview_summary_inputs(target, upstream, es, context, on_progress, optional_model_ids):
    definition = MetricDefinition(
        id=target["id"], module=target["module"], inputs=target.get("inputs") or {},
        params={k: v for k, v in target.items() if k not in ("id", "module", "inputs")},
    )
    observed = {}

    def capture(metric, body, response):
        observed[metric] = _es_scope(body, response)

    with preview_inference(False) as warnings:
        results = execute_metrics(
            es, tuple(dict.fromkeys(definition.inputs.values())), upstream,
            {**context, "_summary_input_es_evidence": capture},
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

    def search_scopes(mid):
        pending = [mid]
        seen = set()
        for item in pending:
            if item in seen:
                continue
            seen.add(item)
            if item in observed:
                yield {"metric": item, **observed[item]}
            pending.extend((defs[item].get("inputs") or {}).values())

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
            "searches": list(search_scopes(mid)),
        })
    logger.info("Summary input preview metric=%s sources=%d period_kind=%s (no model)",
                definition.id, len(sources), period_kind)
    return {"summaryInputs": True, "sources": sources, "period": period, "periodKind": period_kind,
            "numbers": numbers, "minimum": definition.int_param("min_numbers", default=6),
            "skippedEnhancements": sorted(optional_model_ids)}
