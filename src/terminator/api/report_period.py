"""Estimate the report period from date bounds without loading documents or running models."""
from typing import Any

from terminator.agent_core import TerminatorAgent
from terminator.analysis.metrics.execution import _request
from terminator.analysis.metrics._query_plan import build_metric_definitions, order_metric_dependencies
from terminator.config.profile import load_metric_requirements
from terminator.render.renderers_core import report_period_label


# These modules emit month/month_key values consumed by report_period_label.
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
    # Reuse the actual run's target-month filter and per-metric scope overrides.
    ctx = TerminatorAgent.query_context(None, None, data, data['es_index'])
    ctx['data_profile'] = data
    groups = {}
    for mid in order:
        if defs[mid].module not in _MONTH_MODULES:
            continue
        body = _request(defs[mid], ctx).body or {}
        query = body.get('query', {'match_all': {}})
        # Province breakdown returns a single focus month, not the entire histogram.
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
