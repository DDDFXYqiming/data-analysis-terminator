"""Estimate the report period from date bounds without loading documents or running models."""
from typing import Any

from terminator.agent_core import TerminatorAgent
from terminator.analysis.metrics.execution import _request
from terminator.analysis.metrics._query_plan import build_metric_definitions, order_metric_dependencies
from terminator.config.profile import load_metric_requirements
from terminator.render.renderers_core import report_period_label


_MONTH_MODULES = {
    'period_summary', 'trend_stats', 'subcategory_series', 'multidimensional_breakdown',
    'multi_level_anomaly', 'region_month', 'category_anomaly_series',
}


def _dates(node):
    for agg in node.values():
        field = agg.get('date_histogram', {}).get('field')
        if field:
            yield field
        yield from _dates(agg.get('aggs', {}))


def estimate_period(cfg: dict[str, Any], path: str, es) -> str:
    data = cfg['data']
    defs = build_metric_definitions(cfg['metrics']['metrics'])
    order = order_metric_dependencies(load_metric_requirements(path).ids, defs)
    ctx = TerminatorAgent.query_context(None, None, data, data['es_index'])
    ctx['data_profile'] = data
    groups = {}
    for mid in order:
        if defs[mid].module not in _MONTH_MODULES:
            continue
        body = _request(defs[mid], ctx).body or {}
        query = body.get('query', {'match_all': {}})
        focus_only = defs[mid].module == 'region_month'
        for field in _dates(body.get('aggs', {})):
            groups[(field, repr(query), focus_only)] = query
    if not groups:
        return ''
    aggs = {
        str(i): {'filter': query, 'aggs': {
            op: {op: {'field': field, 'format': 'yyyy-MM'}}
            for op in (('max',) if focus_only else ('min', 'max'))
        }} for i, ((field, _, focus_only), query) in enumerate(groups.items())
    }
    result = es.options(request_timeout=1.5, max_retries=0).search(
        index=data['es_index'], size=0, track_total_hits=False, aggs=aggs, timeout='1s',
    )
    if result.get('timed_out') or result.get('_shards', {}).get('failed'):
        return ''
    return report_period_label({'bounds': [
        {'month': bucket[op].get('value_as_string')}
        for bucket in result['aggregations'].values() for op in ('min', 'max') if op in bucket
    ]})


def month_field(data):
    from terminator.data.source import local

    if local(data) or data.get("history_origin"):
        return None
    name = str(data.get("month_field") or "data_month")
    kind = (data.get("field_types") or {}).get(name)
    return name if kind in {"integer", "keyword", "string"} or (
        kind is None and (data.get("month_field") or data.get("target_month"))
    ) else None


def month_candidates(data, default_index, es):
    """Only return complete, valid month buckets from the configured source and allowed row set."""
    import re

    from terminator.analysis.portable.elasticsearch import _filter
    from terminator.analysis.portable.query import primary_query

    field = month_field(data)
    index = str(data.get("es_index") or default_index)
    if not field or not index or re.search(r"[,\s*?:]", index):
        raise ValueError("此方案未指定可核对的单一月份来源")
    client = es.options(request_timeout=3, max_retries=0)
    mappings = client.indices.get_mapping(index=index)
    if len(mappings) != 1:
        raise ValueError("只有明确的单个索引可核对报告月份")
    # A single-index alias remains the search target; do not bypass its row filter.
    spec = next(iter(mappings.values())).get("mappings", {}).get("properties", {}).get(field, {})
    if (spec.get("type") not in {"keyword", "integer", "long", "short", "byte", "unsigned_long"}
            or spec.get("doc_values") is False or any(k in spec for k in ("normalizer", "null_value", "script"))):
        raise ValueError("月份字段须是可精确核对的关键词或整数字段")
    # Remove only the focus; existing row policies remain in force.
    scope = {**data, "target_month": None}
    query = _filter(primary_query({"data_profile": scope}))
    result = client.search(index=index, size=0, track_total_hits=False, query=query, timeout="2s",
                           allow_partial_search_results=False,
                           aggs={"month_options": {"terms": {"field": field, "size": 600}}})
    group = result["aggregations"]["month_options"]
    if result.get("timed_out") or result["_shards"].get("failed") or group.get("sum_other_doc_count"):
        raise ValueError("月份清单未能完整核对，请重试")
    return sorted({str(row["key"]) for row in group["buckets"]
                   if row.get("doc_count", 0) > 0 and re.fullmatch(r"[0-9]{4}(?:0[1-9]|1[0-2])", str(row["key"]))})
