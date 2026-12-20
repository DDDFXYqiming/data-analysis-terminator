"""Sample-only adapters for the project's existing metric result contracts."""
from __future__ import annotations

from contextlib import closing
from copy import copy
from datetime import date
import json

from terminator.analysis.portable.derived import check_inputs
from terminator.api.schema_sample_query import SampleSearch, UnsupportedSample
from terminator.config.schema import MetricDefinition
from terminator.data.dataset import SQL_TYPES, Snapshot, connect

EXAMPLE_SUFFIXES = "甲乙丙丁"

# Review each adapter before admitting it: no path reads, real datasets, or model
# access. In particular, do not discover arbitrary module callbacks here.
_QUERY = frozenset("""
    nested_terms classified_distribution monthly_comparison duration_percentiles filter_count
    filters top_hits_by_term nested_top_hits emotion_dist sliding_window_warning
    daily_top_problems daily_anomaly_warning daily_two_chapter_summary configurable_daily_overall
    configurable_ranked_group summary_overall_analysis anomaly_province
    duplicate_groups elapsed_duration_audit topic_facts trend_stats entity_scale region_catalog classification_matrix
    period_quality group_quality time_slot_distribution filtered_share category_concentration
    region_month subcategory_series group_share multidimensional_breakdown
    low_volume_catalog terminology_check multi_level_anomaly
""".split())
_DERIVED = frozenset("""
    region_flags period_decomposition target_attainment direct_standardization rank_movement
    metric_formula ordered_funnel cohort_retention pairwise_correlation topic_coverage issue_summary
    top_topics topic_hotspots subcategory_topics subcategory_objects category_anomaly_series action_plan
""".split())
_DEMO_TEXT = frozenset({"root_causes", "checklist", "suggestions", "topic_assessment", "chapter_summary",
                       "period_summary", "history_compare"})
_PORTABLE = frozenset("""
    directional_contribution cumulative_contribution monthly_target_comparison rank_correlation
    entry_channel_funnel event_retention calendar_series calendar_comparison calendar_accumulation
    calendar_rolling within_group_rank pivot_matrix scope_share object_conversion row_formula case_calculation
""".split())
_LOCAL = frozenset({"source_key_audit", "lookup_reconcile", "latest_key_rows", "column_quality",
                    "explicit_distinct", "source_cleaning"})
_PROJECTION_QUERY = frozenset({"terms_distribution", "terms_nested", "date_histogram_nested", "sample_records"})
EXTENSIONS = _QUERY | _DERIVED | _PORTABLE | _DEMO_TEXT | _LOCAL
EMBEDDED_FACTS = {"rows", "data", "before", "after", "target_rows", "source_path", "history_items"}


def sample_month(data):
    try:
        text=str(data.get("target_month") or "").replace("-","")
        return date(int(text[:4]),int(text[4:6]),1)
    except ValueError:
        return date(2026,6,1)


def query_hints(body, schema, hints):
    """Use categorical literals declared by the metric, never observed source values."""
    if isinstance(body, list):
        for node in body:
            query_hints(node, schema, hints)
    elif isinstance(body, dict):
        for k, value in body.items():
            if k in {"term", "terms"} and isinstance(value, dict):
                for field, candidate in value.items():
                    if schema.get(field) not in {"string", "text", "keyword", "integer", "boolean"}:
                        continue
                    if isinstance(candidate, dict):
                        candidate = candidate.get("value")
                    for v in candidate if isinstance(candidate, list) else [candidate]:
                        if (type(v) in {str, int, bool} and (not isinstance(v, str) or len(v) <= 80)
                                and v not in hints[field] and len(hints[field]) < 4):
                            if schema[field] in {"string", "text", "keyword"}:
                                hints[field].append(str(v))
                            elif schema[field] == "integer" and type(v) is int:
                                hints[field].append(v)
                            elif schema[field] == "boolean" and type(v) is bool:
                                hints[field].append(v)
            query_hints(value, schema, hints)


def extension_result(definition, context, inputs, facts, full_schema, calculate, plan, bodies):
    from terminator.analysis.metrics._registry import metric_module

    module = metric_module(definition.module)
    name = definition.module
    if definition.inputs and name in {"row_formula", "within_group_rank", "category_concentration"}:
        return None  # A complete saved-result input must come from the actual scheme.
    if name == "duplicate_groups":
        from terminator.analysis.metrics.standalone.duplicate_intake import enabled as intake_enabled
        from terminator.analysis.metrics.standalone.similar_review import enabled

        if enabled(definition.params) or intake_enabled(definition.params) or definition.params.get("duplicate_joint_review") is True:
            return None  # Synthetic previews do not stand in for candidate evidence.
    if name == "elapsed_duration_audit":
        from terminator.analysis.metrics.standalone.duration_quality_cube import needs_observed_quality

        if needs_observed_quality(definition.params) or definition.params.get("duration_joint_review") is True:
            return None  # Do not present synthetic evidence or missing counts as observed.
    if name == "topic_facts" and definition.params.get("topic_text_review") is True:
        return None  # Synthetic preview is not proof of text review coverage.
    ctx = {**context, "metric_inputs": inputs}
    if plan is not None:
        response = calculate(plan, definition.id)
        if not response["total"]:
            return None
        check_inputs(definition, inputs)
        return module.normalize(definition, response, ctx)
    if name == "result_projection":
        if set(inputs) == {"source"}:
            return module.normalize(definition, {}, ctx)
        return None
    if name in _LOCAL:
        if name == "column_quality":
            from terminator.analysis.metrics.standalone.score_topics import enabled

            if enabled(definition.params):
                return None  # No fabricated low-score evidence.
        if ctx.get("snapshot") is None:
            return None
        # The real snapshot reader binds typed scope, not an ES DSL.
        value = module.normalize(definition, {}, {k: v for k, v in ctx.items() if k != "query"})
        if value.get("status") == "missing_source":
            return None
        return {**value, "scope": f"示例数据（与已导入数据无关）· {value.get('scope') or ''}"}
    # Old ES modules don't implement typed row filters in normal real-data runs.
    # Never illustrate a wider/unfiltered value for the same saved specification.
    if context.get("data_profile", {}).get("row_filters") and name in _QUERY | _DEMO_TEXT | _PROJECTION_QUERY:
        return None
    search = SampleSearch(facts, full_schema, context.get("data_profile", {}).get("month_field"),
                          allow_builtin_hour=name == "time_slot_distribution")
    ctx["es"] = search
    if name == "history_compare":
        return _history_example(module, definition, ctx, search)
    if name == "multi_level_anomaly":
        module = copy(module)
        module._feedback = lambda definition, board: {}
    if name in _QUERY | _DEMO_TEXT | _PROJECTION_QUERY:
        body = bodies[definition.id] if definition.id in bodies else projection_body(
            definition, module.build_query(definition, ctx), full_schema)
        response = search.search(body=body) if body is not None else {}
        if body is not None and not response["hits"]["total"]["value"]:
            return None
    else:
        response = {}

    if name in _DEMO_TEXT:
        return _demo_text(module, definition, response, ctx)

    if name in _DERIVED | _PORTABLE:
        if not inputs and not getattr(module, "CONSTANT_EXPRESSION", False):
            return None
        check_inputs(definition, inputs)
        if name in {"top_topics", "topic_hotspots", "subcategory_topics"}:
            definition = MetricDefinition(id=definition.id, module=name, inputs=definition.inputs,
                                          params={**definition.params, "meaning_prompt": ""})
    value = module.normalize(definition, response, ctx)
    if isinstance(value, dict) and value.get("errors") and not value.get("rows"):
        return None
    return value


def _demo_text(module, definition, response, context):
    mid, name = definition.id, definition.module
    if name in {"root_causes", "checklist", "suggestions"}:
        buckets = response["aggregations"][mid]["buckets"]
        labels = [{"label": b["key"], "count": b["doc_count"]} for b in buckets]
        if not labels:
            return None
        rows = [{"建议方向": item["label"], "优先级": i, "具体举措": "核对该组的示例记录",
                 "建议来源": "示例统计", "预期效果": "便于核对分组口径"}
                for i, item in enumerate(labels, 1)]
        if name == "suggestions":
            return {"id": mid, "top_labels": labels, name: json.dumps(rows, ensure_ascii=False),
                    "suggestions_items": rows}
        if name == "checklist":
            parts = ["| 问题类型 | 件数 | 核对项 |", "| --- | ---: | --- |"]
            parts.extend(f"| {label['label']} | {label['count']} | 核对示例记录 |" for label in labels)
            return {"id": mid, "top_labels": labels, name: "\n".join(parts)}
        label = labels[0]
        return {"id": mid, "top_labels": labels[:5],
                name: f"示例中「{label['label']}」有 {label['count']} 条，实际原因需结合明细核对。"}
    if name == "topic_assessment":
        facts = context["metric_inputs"]["facts"]["ranked"]
        return {"id": mid, "by_problem": {
            row["problem"]: {"cause_category": "示例待核对", "cause_analysis": "根据示例明细检查记录归类",
                             "action": "抽查同组记录", "benefit": "确认分类口径", "owner": "示例经办人"}
            for row in facts}}
    # Work with a private copy, not a shared class/instance or a global mock.
    renderer = copy(module)
    if name == "chapter_summary":
        renderer._llm = lambda prompt, payload, max_chars: "示例：本节汇总了下列合成指标，实际报告请以取数结果为准。"
        params = {**definition.params, "verify_terms": False, "prompt": "仅用于示例"}
    else:
        renderer._llm = lambda prompt, payload: (
            f"示例：{payload['period']}共 {payload['sample_total']} 条记录，按当前档案分组呈现。"
        )
        params = {**definition.params, "prompt": "仅用于示例"}
    demo = MetricDefinition(id=mid, module=name, params=params, inputs=definition.inputs)
    return renderer.normalize(demo, response, context)


def insert_facts(db, schema, rows):
    if len(rows) > 24 or len(schema) > 128:
        raise ValueError("示例事实超出本地样例上限")
    db.execute("CREATE TABLE records (" + ", ".join(f"c{i} {SQL_TYPES[kind]}" for i, kind in enumerate(schema.values())) + ")")
    if rows:
        slots = "(" + ", ".join("?" for _ in schema) + ")"
        parameters = [v for row in rows for v in row]
        db.execute("INSERT INTO records VALUES " + ", ".join([slots] * len(rows)), parameters)


def snapshot(path, schema, facts):
    if not schema:
        return None
    with closing(connect(path, read_only=False)) as db:
        insert_facts(db, schema, [tuple(row.get(key) for key in schema) for row in facts])
    return Snapshot(dataset="schema-example", version=1, path=path, schema=schema, rows=len(facts),
                    created="", imported=len(facts), mode="sample", owner="")


def auxiliary_example(definition, primary, facts, path):
    from terminator.data.link_sources import keys

    p = definition.params
    if definition.module == "lookup_reconcile":
        left, right = keys(p.get("lookup_left_keys")), keys(p.get("lookup_right_keys"))
        out = keys(p.get("lookup_columns"), maximum=24)
        if len(left) != len(right) or len(set(right + out)) != len(right + out):
            return None
        # A unique dictionary for some of the actual sample keys. At least one
        # synthetic primary key can remain unmatched for a left-join preview.
        schema = dict(zip(right, (primary[k] for k in left), strict=True))
        schema.update({k: "string" for k in out})
        distinct = list(dict.fromkeys(tuple(row[k] for k in left) for row in facts))
        rows = [{**dict(zip(right, values, strict=True)),
                 **{k: f"{k[:30]}示例{EXAMPLE_SUFFIXES[i % 4]}" for k in out}} for i, values in enumerate(distinct[:8])]
        return snapshot(path, schema, rows)
    if definition.module == "source_key_audit" and p.get("audit_source") == "auxiliary":
        names = keys(p.get("audit_keys"))
    elif definition.module == "column_quality" and p.get("quality_source") == "auxiliary":
        from terminator.analysis.metrics.standalone.quality_columns import parse_rules
        names = list(parse_rules(p.get("quality_rules")))
    elif definition.module == "source_cleaning" and p.get("clean_source") == "auxiliary":
        from terminator.analysis.metrics.standalone.source_cleaning import configuration
        _, name, _, _, _, _, _, _ = configuration(p)
        names = [name]
    else:
        return None
    schema = {k: "string" for k in names}
    return snapshot(path, schema, [{k: f"{k[:30]}示例{EXAMPLE_SUFFIXES[i % 4]}" for k in names} for i in range(8)])


def _history_example(module, definition, context, search):
    p = definition.params
    theme = p.get("theme_field") or "topic"
    if theme not in search.schema:
        return None
    province = p.get("province_field") or "region"
    phrase = p.get("phrase_field") or "匹配短语"
    distinct = {}
    for row in search.rows:
        if isinstance(row[theme], str):
            distinct.setdefault(row[theme], row.get(province, ""))
    if not distinct:
        return None
    previous = sample_month(context["data_profile"]).year - 1
    rows = [{phrase: item, "year": str(previous), "category": item, "problem": f"往期示例：{item}",
             "province": district, "resolved": "是" if i == 0 else "否"}
            for i, (item, district) in enumerate(list(distinct.items())[:2])]
    renderer = copy(module)
    renderer._rows = lambda definition: ("合成历史清单（未读取文件）", rows)
    query = renderer.build_query(definition, context)
    value = renderer.normalize(definition, search.search(body=query), context)
    return {**value, "source_path": ""}


def projection_body(definition, body, schema):
    if body is None:
        return None
    if definition.module == "sample_records":
        requested = definition.params.get("fields")
        if not isinstance(requested, list) or any(k not in schema for k in requested):
            raise ValueError("样例明细需要已声明的字段")
    if definition.module == "time_slot_distribution":
        # This fixed built-in hour-of-day query has a direct local equivalent.
        # Do not evaluate the Elasticsearch script or accept user scripts.
        hours = body["aggs"][definition.id]["aggs"]["by_hour"]["terms"]
        script = hours.get("script")
        field = script.get("params", {}).get("field") if isinstance(script, dict) else None
        if (not isinstance(field, str) or hours != {
            "size": 24, "script": {"lang": "painless",
                "source": "doc[params.field].size() == 0 ? -1 : doc[params.field].value.getHour()",
                "params": {"field": field}},
        }):
            raise UnsupportedSample("未知的小时统计定义")
        hours.pop("script")
        hours["sample_hour_field"] = field
    if definition.module == "period_summary":
        aggs = body["aggs"]
        for name in ("l2", "timely", "solve", "over24"):
            if aggs[name]["terms"]["field"] not in schema:
                aggs.pop(name)
        if aggs["satisf_count"]["filter"]["range"].keys() - schema.keys():
            for name in ("satisf", "satisf_count", "satisf_invalid"):
                aggs.pop(name)
    return body
