from __future__ import annotations

from typing import Any

from terminator.config.schema import MetricDefinition

LOCAL_FACTS_ONLY = frozenset({"topic_coverage", "topic_hotspots", "subcategory_topics"})

DERIVED = LOCAL_FACTS_ONLY | frozenset({"period_decomposition", "target_attainment", "direct_standardization", "region_flags", "result_projection", "result_key_join", "rank_movement", "metric_formula", "source_key_audit", "lookup_reconcile", "latest_key_rows", "column_quality", "explicit_distinct", "source_cleaning", "archive_rollforward_series", "classification_review", "auxiliary_evidence", "category_concentration"})


def _require_shape(result: dict, dimensions: list[str], measures: dict[str, set[str]]) -> None:
    actual = {d["key"] for d in result["dimensions"]}
    if len(actual) != len(dimensions) or actual != set(dimensions):
        raise ValueError(f"上游 {result['id']} 分组粒度不符，需要 {dimensions or '整表'}")
    fields = {m["key"]: m["op"] for m in result["measures"]}
    for name, ops in measures.items():
        if fields.get(name) not in ops:
            raise ValueError(f"上游 {result['id']} 需要列 {name}，计算方式为 {' / '.join(sorted(ops))}")


def check_inputs(definition: MetricDefinition, inputs: dict[str, dict[str, Any]]) -> None:
    if definition.module in ("directional_contribution", "cumulative_contribution", "result_projection", "result_key_join", "metric_formula", "auxiliary_evidence", "category_concentration"):
        return
    if definition.module == "period_decomposition" and definition.params.get("adjacent_periods") is True:
        # Opt-in requires both exact scopes and full grain in the dedicated normalizer.
        return
    sources = [v for v in inputs.values() if isinstance(v.get("measures"), list) and v.get("engine")]
    if not sources:
        return
    if any(not v.get("complete") or v.get("approximate") is not False for v in sources):
        raise ValueError("上游分析结果存在截断或近似，无法用作完整的派生输入")
    saved_rank = definition.module == "within_group_rank" and "rank_result_rows" in definition.params
    saved_formula = definition.module == "row_formula" and "formula_result_rows" in definition.params
    if len(sources) != len(inputs) or (definition.module not in DERIVED and not (saved_rank or saved_formula)):
        raise ValueError("该模块没有声明如何使用通用聚合结果，请检查上游输入")
    params = definition.params
    if {"rows", "data", "query", "before", "after"} & params.keys():
        raise ValueError("使用上游结果时不能同时提供原始行或查询")
    if definition.module == "period_decomposition":
        keys = {params.get("before_metric") or "before", params.get("after_metric") or "after"}
        if len(keys) != 2 or keys != inputs.keys():
            raise ValueError("分解变化需要分别绑定上期和本期的分组计数")
        group = params.get("group_key") or "group"
        value = params.get("count_key") or "count"
        signatures = set()
        for result in sources:
            _require_shape(result, [group], {value: {"count"}})
            dimension = result["dimensions"][0]
            measure = next(m for m in result["measures"] if m["key"] == value)
            signatures.add((dimension["field"], dimension.get("grain"), measure.get("field"), measure["unit"], result["timezone"]))
        if len(signatures) != 1:
            raise ValueError("两期分组字段、计数口径、单位或时区不一致")
    elif definition.module == "region_flags":
        if not params.get("checks"):
            raise ValueError("区域标记需要声明检查项")
        for check in params["checks"]:
            name = check.get("source") or check.get("name")
            if name not in inputs or check.get("mode") not in ("count", "field"):
                raise ValueError("通用区域标记只支持已绑定的计数或数值列")
            measures = {"count": {"count"}}
            if check["mode"] == "field":
                measures[check.get("value_field")] = {"sum", "avg", "distinct", "count"}
            _require_shape(inputs[name], ["key"], measures)
    else:
        if len(sources) != 1:
            raise ValueError("此派生指标只能绑定一张同粒度的上游表")
        result = sources[0]
        additive = {"sum", "count"}
        if definition.module == "direct_standardization":
            _require_shape(result, [params.get("group_field") or "group", params.get("stratum_field") or "stratum"], {
                params.get("success_field") or "successes": additive,
                params.get("denominator_field") or "denominator": additive,
            })
        elif definition.module == "target_attainment":
            allowed = additive if str(params.get("agg") or "sum").strip().lower() == "sum" else additive | {"avg", "distinct"}
            measures = {params.get("actual_field") or "actual": allowed}
            if not params.get("target_rows"):
                measures[params.get("target_field") or "target"] = allowed
            _require_shape(result, [params["group_field"]] if params.get("group_field") else [], measures)
