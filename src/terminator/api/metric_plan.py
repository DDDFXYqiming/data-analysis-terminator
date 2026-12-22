from __future__ import annotations

from collections import deque
from typing import Any

from terminator.analysis.metrics.result_contract import FACT_INPUTS, check_facts
from terminator.analysis.metrics._registry import UNIVERSAL_PARAMS, metric_module

_META_KEYS = ("id", "module", "inputs", "required_fields", "title", "desc")

_FIELD_PARAMS = (
    "field",
    "date_field",
    "group_field",
    "label_field",
    "value_field",
    "key_field",
    "content_field",
    "time_field",
    "entity_key",
    "time_key",
    "stats_field",
    "parent_field",
    "province_field",
    "object_field",
    "theme_field",
    "category_field",
    "category_two_field",
)

def _check_inputs(metric_id, item, by_id, findings):
    inputs = item.get("inputs", {})
    if not isinstance(inputs, dict):
        return
    module = item["module"]
    if module == "metric_formula" and all(isinstance(x, str) for x in inputs.values()):
        from terminator.analysis.metrics.standalone.formulas import check_formula_links

        try:
            check_formula_links(item, by_id)
        except ValueError as exc:
            findings.append(_finding("formula", metric_id, "formula_expression", str(exc)))
    if module == "result_key_join":
        from terminator.analysis.metrics.standalone.result_key_join import check_binding as check_join

        try:
            check_join(item, by_id)
        except ValueError as exc:
            findings.append(_finding("input_type", metric_id, "inputs", str(exc)))
    if module == "result_projection":
        from terminator.analysis.metrics.standalone.result_projection import check_binding

        try:
            check_binding(item, by_id)
        except ValueError as exc:
            findings.append(_finding("input_type", metric_id, "inputs.source", str(exc)))
    if module == "rank_movement" and all(isinstance(x, str) for x in inputs.values()):
        from terminator.analysis.metrics.standalone.group_ranking import check_ranking_links

        try:
            check_ranking_links(item, by_id)
        except ValueError as exc:
            findings.append(_finding("input_type", metric_id, "inputs", str(exc)))
    if module in FACT_INPUTS and isinstance(inputs.get("facts", ""), str):
        try:
            check_facts(item, by_id)
        except ValueError as exc:
            findings.append(_finding("input_type" if "facts" in inputs else "missing_input", metric_id, "inputs.facts", str(exc)))
    if module == "directional_contribution":
        from terminator.analysis.metrics.standalone.contribution_windows import check_bindings

        try:
            check_bindings(item, by_id)
        except (ValueError, KeyError, TypeError) as exc:
            findings.append(_finding("input_type", metric_id, "inputs", str(exc)))
    if module == "period_decomposition":
        from terminator.analysis.metrics.standalone.adjacent_periods import check_binding

        try:
            check_binding(item, by_id)
        except ValueError as exc:
            findings.append(_finding("input_type", metric_id, "inputs", str(exc)))
        if item.get("adjacent_periods") is True:
            return
    if module == "period_decomposition" and (inputs or item.get("before_metric") or item.get("after_metric")):
        for phase in ("before", "after"):
            if item.get(phase) is not None:
                continue
            slot = item.get(phase + "_metric", phase)
            if not valid_reference(slot) or slot not in inputs:
                findings.append(_finding("missing_input", metric_id, f"inputs.{slot}", f"请为 {phase} 指定分组计数的上游指标"))
            elif isinstance(inputs[slot], str) and by_id.get(inputs[slot], {}).get("module") == "count_total":
                findings.append(_finding("input_type", metric_id, f"inputs.{slot}", "总数没有分组行，请改用分组计数指标"))


def valid_reference(value: Any) -> bool:
    return isinstance(value, str) and bool(value) and value == value.strip()


def _as_list(value):
    if value is None:
        return []
    if isinstance(value, (list, tuple)):
        return list(value)
    return [value]


def _finding(kind, metric, where, hint):
    return {"kind": kind, "metric": metric, "where": where, "hint": hint}


_DATE_TYPES = frozenset({"date", "datetime"})
_NUMERIC_TYPES = frozenset({
    "number", "integer", "float", "double", "long", "short", "byte",
    "scaled_float", "half_float", "unsigned_long",
})


def _type_conflict(module_name, param_key, field_name, types):
    from terminator.api.modules import _FIELD_TYPE_RULES

    want = _FIELD_TYPE_RULES.get((module_name, param_key))
    if not want:
        return None
    actual = types.get(field_name)
    if not actual:
        return None

    actual_is_date = actual in _DATE_TYPES
    if want == "datetime" and not actual_is_date:
        return (
            "「%s」的类型是 %s，但 %s.%s 要时间列 —— "
            "拿它做日期直方图会取不到数或报错" % (field_name, actual, module_name, param_key)
        )
    if want == "not_datetime" and actual_is_date:
        return (
            "「%s」的类型是 %s（时间列），但 %s.%s 要分类列 —— "
            "按它分组会把每一天裂成一组，不是「类别」" % (field_name, actual, module_name, param_key)
        )
    if want == "numeric" and actual not in _NUMERIC_TYPES:
        return "「%s」的类型是 %s，但 %s.%s 要数值列" % (field_name, actual, module_name, param_key)
    return None


def validate_metric_plan(metrics, available_fields=None, field_types=None):
    findings = []
    if not isinstance(metrics, list):
        return {
            "ok": False,
            "findings": [_finding("bad_payload", None, "metrics", "metrics 必须是数组")],
            "order": [],
            "cycle": [],
            "metric_count": 0,
        }

    by_id = {}
    for index, item in enumerate(metrics):
        if not isinstance(item, dict):
            findings.append(_finding("bad_payload", None, "metrics[%d]" % index, "每一项必须是对象"))
            continue
        metric_id = item.get("id")
        if not valid_reference(metric_id):
            findings.append(_finding("missing_id", None, "metrics[%d]" % index, "id 必须是非空字符串且首尾不能有空格"))
            continue
        if metric_id in by_id:
            findings.append(_finding("duplicate_id", metric_id, "metrics[%d]" % index,
                                     "id 重复，后一个会覆盖前一个；改成不同的 id"))
            continue
        by_id[metric_id] = item

    field_pool = None
    if available_fields is not None:
        field_pool = {str(f) for f in available_fields}

    types = None
    if field_types is not None and isinstance(field_types, dict):
        types = {str(k): str(v).strip().lower() for k, v in field_types.items()}

    dependencies = {mid: [] for mid in by_id}
    for metric_id, item in by_id.items():
        inputs = item.get("inputs", {})
        if not isinstance(inputs, dict):
            findings.append(_finding("bad_inputs", metric_id, "inputs", "inputs 必须是上游槽位到指标 id 的映射"))
        else:
            for slot, target in inputs.items():
                if not valid_reference(slot) or not valid_reference(target):
                    findings.append(_finding("bad_inputs", metric_id, f"inputs.{slot}" if slot else "inputs",
                                             "上游槽位和指标 id 必须是非空字符串且首尾不能有空格"))
                elif target not in by_id:
                    findings.append(_finding("missing_input", metric_id, f"inputs.{slot}",
                                             f"指向的指标 {target} 不在这份计划里"))
                else:
                    dependencies[metric_id].append(target)

        module_name = item.get("module")
        if not valid_reference(module_name):
            findings.append(_finding("unknown_module", metric_id, "module", "module 必须是非空字符串且首尾不能有空格"))
            continue
        try:
            module = metric_module(module_name)
        except ValueError:
            findings.append(_finding("unknown_module", metric_id, "module",
                                     "没有这个模块，检查拼写或换一个已注册的模块"))
            continue

        _check_inputs(metric_id, item, by_id, findings)
        if module_name == "aggregate":
            from terminator.analysis.portable import AnalysisSpec

            try:
                if inputs:
                    raise ValueError("通用聚合只能从当前数据集取数")
                spec = AnalysisSpec.model_validate({k: v for k, v in item.items() if k not in {"id", "module", "inputs", "title", "desc"}})
                if field_pool is not None and not spec.fields() <= field_pool:
                    raise ValueError("字段不在当前方案中：" + "、".join(sorted(spec.fields() - field_pool)))
                if field_types:
                    spec.check_fields(field_types)
            except ValueError as exc:
                findings.append(_finding("bad_analysis", metric_id, "measures", str(exc)))
            continue
        if callable(getattr(module, "build_analysis", None)) and (types or not getattr(module, "ANALYSIS_NEEDS_CONTEXT", False)):
            from terminator.analysis.portable.runtime import build_analysis
            from terminator.config.schema import MetricDefinition

            try:
                spec = build_analysis(module, MetricDefinition(metric_id, module_name,
                    params={k:v for k,v in item.items() if k not in _META_KEYS},
                    inputs=inputs if isinstance(inputs, dict) else {}), {"data_profile": {"field_types": types or {}}})
                if spec is not None and types:
                    spec.check_fields(types)
            except (ValueError, TypeError) as exc:
                findings.append(_finding("bad_analysis", metric_id, "fields", str(exc)))
        if module_name == "trend_stats":
            if field_pool is not None and "field" not in item and "created_at" not in field_pool:
                findings.append(_finding("missing_field", metric_id, "field", "请指定趋势分析使用的时间列"))
            for key in ("growth_top_n", "group_size"):
                if key in item and (type(item[key]) is not int or item[key] < (1 if key == "group_size" else 0)):
                    findings.append(_finding("bad_limit", metric_id, key, "请使用有效的整数条数，分组上限至少为 1，排行条数不能为负"))
        allowed = set(getattr(module, "PARAM_KEYS", ())) | set(UNIVERSAL_PARAMS)
        for key in item:
            if key in _META_KEYS or key in allowed:
                continue
            findings.append(_finding("undeclared_param", metric_id, key,
                                     "%s 不认这个参数，会被静默忽略" % module_name))

        if module_name in ("terms_distribution", "classified_distribution") and not valid_reference(item.get("field")):
            findings.append(_finding("missing_field", metric_id, "field", "分组字段必须是非空字符串且首尾不能有空格"))
            continue
        if field_pool is not None:
            for key in ("required_fields", *_FIELD_PARAMS):
                for field_name in _as_list(item.get(key)):
                    if not valid_reference(field_name) or field_name not in field_pool:
                        findings.append(_finding("unknown_field", metric_id, key, f"字段池里没有 {field_name}"))
                    elif types:
                        conflict = _type_conflict(module_name, key, field_name, types)
                        if conflict:
                            findings.append(_finding("type_mismatch", metric_id, key, conflict))

    order = _topological_order(dependencies, findings)
    cycle_nodes = {f["metric"] for f in findings if f["kind"] == "input_cycle"}
    return {
        "ok": not findings,
        "findings": findings,
        "order": order,
        "cycle": sorted(cycle_nodes),
        "metric_count": len(by_id),
    }


def _topological_order(dependencies, findings):
    indegree = {mid: len(deps) for mid, deps in dependencies.items()}
    edges = {mid: [] for mid in dependencies}
    for mid, deps in dependencies.items():
        for dep in deps:
            edges[dep].append(mid)

    ready = deque(mid for mid, deg in indegree.items() if deg == 0)
    order = []
    while ready:
        mid = ready.popleft()
        order.append(mid)
        for nxt in edges[mid]:
            indegree[nxt] -= 1
            if indegree[nxt] == 0:
                ready.append(nxt)

    remaining = dependencies.keys() - set(order)
    seen_cycles = set()
    for mid in sorted(remaining):
        path = _find_cycle(mid, dependencies, remaining)
        if not path:
            continue
        nodes = frozenset(path[:-1])
        if nodes in seen_cycles:
            continue
        seen_cycles.add(nodes)
        findings.append(_finding("input_cycle", path[0], "inputs",
                                 "依赖绕成环：%s" % " -> ".join(path)))
    return order


def _find_cycle(start, dependencies, scope):
    stack = [(start, [start])]
    seen = set()
    while stack:
        node, path = stack.pop()
        for dep in dependencies[node]:
            if dep not in scope:
                continue
            if dep == start:
                return path + [start]
            if dep in seen:
                continue
            seen.add(dep)
            stack.append((dep, path + [dep]))
    return []
