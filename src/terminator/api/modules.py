"""指标模块的 introspection 与单指标试跑。

现有 MetricModule 只有 PARAM_KEYS（参数名），没有类型信息。
这里补一层 PARAM_SCHEMA 声明，让前端能按 schema 自动渲染参数表单。
"""

from __future__ import annotations

from dataclasses import dataclass
from graphlib import CycleError, TopologicalSorter
from pathlib import Path
from typing import Any

from terminator.analysis.metrics._registry import get_metric_modules, metric_module
from terminator.analysis.metrics.result_contract import describe, validate_links
from terminator.config.settings import Settings
from terminator.analysis.portable.runtime import engine_support, execution_kind, local_support
from terminator.data.source import local
from terminator.progress import ProgressCallback

_FIELD_TYPE_RULES: dict[tuple[str, str], str] = {
    ("entry_channel_funnel", "event_time_field"): "datetime",
    ("entry_channel_funnel", "event_entity_field"): "not_datetime",
    ("entry_channel_funnel", "event_action_field"): "not_datetime",
    ("entry_channel_funnel", "entry_channel_field"): "not_datetime",
    ("event_retention", "event_time_field"): "datetime",
    ("event_retention", "event_entity_field"): "not_datetime",
    ("event_retention", "event_action_field"): "not_datetime",
    ("date_histogram", "field"): "datetime",
    ("date_histogram_nested", "field"): "datetime",
    ("date_range", "field"): "datetime",
    ("monthly_comparison", "field"): "datetime",
    ("duration_percentiles", "field"): "numeric",
    ("trend_stats", "field"): "datetime",
    ("period_decomposition", "time_field"): "datetime",
    ("directional_contribution", "group_field"): "not_datetime",
    ("directional_contribution", "before_field"): "numeric",
    ("directional_contribution", "after_field"): "numeric",
    ("cumulative_contribution", "category_field"): "not_datetime",
    ("cumulative_contribution", "weight_field"): "numeric",
    ("rank_correlation", "x_field"): "numeric",
    ("rank_correlation", "y_field"): "numeric",
    ("rank_correlation", "group_field"): "not_datetime",
    ("monthly_target_comparison", "group_field"): "not_datetime",
    ("monthly_target_comparison", "month_date_field"): "datetime",
    ("monthly_target_comparison", "actual_field"): "numeric",
    ("monthly_target_comparison", "target_field"): "numeric",
    ("terms_distribution", "field"): "not_datetime",
    ("classified_distribution", "field"): "not_datetime",
}

_TYPE_HINTS: dict[str, dict[str, Any]] = {
    "allowed_regions": {"type": "array", "desc": "允许参与统计的区域值"},
    "category_field": {"type": "string", "desc": "类别字段名"},
    "label_field": {"type": "string", "desc": "标签字段名"},
    "target_value": {"type": "string", "desc": "目标类别值"},
    "reference_value": {"type": "string", "desc": "对照类别值"},
    "unit_text": {"type": "string", "desc": "计量单位"},
    "region_unit": {"type": "string", "desc": "区域单位"},
    "display_labels": {"type": "object", "desc": "显示名映射"},
    "breakdowns": {"type": "object", "desc": "分组名到字段和条数的映射"},
    "sample_fields": {"type": "object", "desc": "样本属性到源字段的映射"},
    "word_replacements": {"type": "object", "desc": "用词替换规则"},
    "llm_enabled": {"type": "boolean", "desc": "启用模型分析"},
    "llm_enrich": {"type": "boolean", "desc": "启用逐行模型分析"},
    "quote_llm": {"type": "boolean", "desc": "用模型筛选引文"},
    "overall_llm_enrich": {"type": "boolean", "desc": "启用模型总述"},
    "reference_prompt": {"type": "string", "desc": "对照类别分析提示词"},
    "quote_template": {"type": "string", "desc": "引用格式"},
    "anomaly_z": {"type": "number", "desc": "异常标准分阈值"},
    "source_sheet": {"type": "string", "desc": "来源工作表"},
    "source_columns": {"type": "object", "desc": "来源表头映射"},
    "field": {"type": "string", "desc": "聚合字段名"},
    "fields": {"type": "array", "itemType": "string", "desc": "字段列表"},
    "size": {"type": "integer", "default": 50, "desc": "返回条数"},
    "limit": {"type": "integer", "desc": "条数上限"},
    "top_n": {"type": "integer", "desc": "取前 N 条"},
    "exclude": {"type": "array", "itemType": "string", "desc": "排除值"},
    "base_filter": {"type": "object", "desc": "额外 ES 过滤条件"},
    "anomaly_flag": {"type": "string", "desc": "异常标记字段值"},
    "top3_share_pct": {"type": "number", "desc": "前三占比阈值"},
    "chart_type": {"type": "enum", "options": ["line", "bar", "pie", "area", "stack", "heat", "line_anomaly"], "default": "bar", "desc": "图表类型"},
    "sub_name": {"type": "string", "desc": "子聚合名称"},
    "sub_agg": {"type": "object", "desc": "子聚合配置"},
    "sub_agg_name": {"type": "string", "desc": "子聚合结果键"},
    "calendar_interval": {"type": "string", "default": "month", "desc": "时间间隔"},
    "scope": {"type": "enum", "options": ["default", "all"], "desc": "统计范围"},
    "format": {"type": "string", "desc": "数值格式"},
    "title": {"type": "string", "desc": "展示标题"},
    "prompt": {"type": "string", "desc": "大模型提示词"},
    "pick": {"type": "object", "desc": "按上游别名选择摘要字段，可用点连接字段路径"},
    "narrative_digits": {"type": "integer", "desc": "摘要中百分比、小时和万单位的小数位"},
    "meaning_prompt": {"type": "string", "desc": "主题释义提示词"},
    "theme_top_n": {"type": "integer", "desc": "展示的重复主题数"},
    "reason_prompt": {"type": "string", "desc": "地区重复原因提示词（正式运行时生成）"},
    "object_field": {"type": "string", "desc": "对象匹配字段"},
    "max_paragraph": {"type": "integer", "desc": "每段最多字符数"},
    "max_total": {"type": "integer", "desc": "全文最多字符数（含换行）"},
    "parent_field": {"type": "string", "desc": "上级分类字段"},
    "growth_top_n": {"type": "integer", "desc": "增幅排名展示数"},
    "history_map": {"type": "object", "desc": "历史对照映射"},
    "threshold": {"type": "number", "desc": "阈值"},
    "province_field": {"type": "string", "desc": "区域字段名"},
    "province_size": {"type": "integer", "desc": "区域取值上限"},
    "catalog_field": {"type": "string", "desc": "清单字段名"},
    "display_top_n": {"type": "integer", "desc": "参与 TOP N 合计的主题数；不改变标签命中率"},
    "emerging_top_n": {"type": "integer", "desc": "新兴前 N"},
    "emerge_min": {"type": "integer", "desc": "新兴最小样本"},
    "evidence_limit": {"type": "integer", "desc": "证据条数上限"},
}


from terminator.analysis.metrics._llm_usage import metric_uses_llm  # noqa: E402

_OUTPUT_FIELDS: dict[str, list[str]] = {
    "count_total": ["total"],
    "terms_distribution": ["items", "total", "buckets"],
    "terms_nested": ["items", "buckets"],
    "classified_distribution": ["items", "totals"],
    "filter_count": ["doc_count", "value", "total", "share_pct"],
    "filters": ["total"],
    "stats_range": ["stats", "buckets"],
    "date_histogram": ["points", "buckets"],
    "date_histogram_nested": ["items", "buckets"],
    "date_range": ["period_min", "period_max"],
    "monthly_comparison": ["buckets"],
    "archive_rollforward_series": ["groupRows", "status", "history_note"],
    "result_projection": ["rows", "columns", "status", "reason", "complete", "source_row_set", "source_label", "source_measure",
                          "blank_labels", "blank_values"],
    "rank_correlation": [
        "rows", "method", "status", "reason", "valid", "excluded", "total", "r", "tied_x", "tied_y", "grouped",
    ],
    "monthly_target_comparison": ["rows", "status", "reason", "scope", "excluded_key_rows"],
    "directional_contribution": [
        "rows", "status", "reason", "complete", "before_total", "after_total", "delta_total",
        "increase", "decrease", "group_count", "rows_omitted", "remainder_increase", "remainder_decrease", "remainder_net",
        "compared_before_total", "compared_after_total", "compared_delta_total", "compared_increase", "compared_decrease",
        "comparable_group_count", "incomparable_group_count", "summaryRows",
    ],
    "cumulative_contribution": [
        "rows", "status", "reason", "complete", "total_weight", "covered_weight", "covered_pct", "first_at",
        "target_pct", "target_group_count", "target_in_visible", "rows_omitted", "negative_count", "missing_count",
    ],
    "period_decomposition": [
        "rows",
        "before_total",
        "after_total",
        "delta_total",
        "increase",
        "decrease",
        "group_count",
        "rows_omitted",
        "truncated",
        "missing_group_rows",
    ],
    "calendar_series": ["rows", "calendarSeries", "labels", "status", "scope", "total", "observations", "excluded_missing_time", "timezone", "reason"],
    "calendar_comparison": ["rows", "calendarSeries", "labels", "status", "scope", "total", "observations", "excluded_missing_time", "timezone", "reason"],
    "calendar_accumulation": ["rows", "calendarSeries", "labels", "status", "scope", "total", "observations", "excluded_missing_time", "timezone", "reason"],
    "calendar_rolling": ["rows", "calendarSeries", "labels", "status", "scope", "total", "observations", "excluded_missing_time", "timezone", "reason"],
    "source_key_audit": ["rows", "auditRows", "scopeSeries", "linkSeries", "labels", "status", "scope", "completeRows", "missingRows",
                         "duplicateGroups", "duplicateRows", "uniqueKeys"],
    "source_cleaning": ["rows", "groupRows", "auditRows", "scope", "cleanColumn", "totalRows", "changedRows", "trimHits", "aliasHits", "fillHits"],
    "explicit_distinct": ["rows", "approximate", "distinct", "capacity", "validRows", "skippedRows", "mode", "scope"],
    "latest_key_rows": ["rows", "summaryRows", "auditRows", "scope", "beforeRows", "keptRows", "excludedRows",
                        "beforeAmount", "keptAmount", "excludedAmount", "emptyKeyRows", "ambiguousGroups"],
    "column_quality": ["scoreSummary", "scoreGroups", "scoreEvidence", "scoreExceptionRows", "rows", "auditRows", "total", "affectedRows", "uncertainRows", "missingColumns", "scope"],
    "expected_group_coverage": ["rows", "summaryRows"],
    "classification_review": ["summaryRows", "flowRows", "reviewRows", "candidateRows", "scope", "status", "mainVersion", "auxVersion", "totalRows", "candidates"],
    "lookup_reconcile": ["rows", "groupRows", "auditRows", "scopeSeries", "linkSeries", "labels", "status", "scope",
                         "rateRows", "summaryRows", "requestedAuxVersion", "per", "unkeyedRows",
                         "groups", "comparableGroups", "unmatchedGroups", "invalidGroups", "emptyGroups",
                         "zeroGroups", "ambiguousGroups",
                         "mainVersion", "auxiliaryVersion", "mainRows", "matchingRows", "emptyKeys", "orphanRows",
                         "unusedDictionaryKeys", "resultRows", "resultAmount"],
    "metric_formula": ["scopeSeries", "labels", "scope", "value", "shown", "reason", "status", "rows", "referenced"],
    "row_formula": ["scopeSeries", "labels", "scope", "rows", "groupRows", "branchRows", "status", "total", "valid", "excluded"],
    "case_calculation": ["scopeSeries", "labels", "scope", "rows", "groupRows", "branchRows", "status", "total", "valid", "excluded"],
    "scope_share": ["scopeSeries", "labels", "scope", "rows", "status", "reason", "allTotal", "selectedTotal", "groups", "listed"],
    "object_conversion": ["scopeSeries", "labels", "scope", "rows", "status", "reason", "baseObjects", "convertedObjects", "rate", "onlyConversion", "excluded"],
    "pivot_matrix": ["rows", "transposed", "pivotSeries", "pivotAxes", "pivotLabels", "pivotLimits", "status", "scope",
                     "totalRecords", "totalAmount", "totalDistinct", "conversionEvidence"],
    "within_group_rank": ["rows", "ranking", "rankSeries", "labels", "status", "scope", "rankSpec", "ranked", "listed", "rankDates"],
    "rank_movement": ["rows", "rankSeries", "labels", "status", "scope", "total"],
    "entry_channel_funnel": ["rows", "status", "reason", "entity_count", "pending", "final_count", "final_pct",
                             "observation_end", "scope", "timezone"],
    "event_retention": ["rows", "status", "reason", "cohort_count", "entity_count", "observation_end", "scope",
                        "grain", "week_start", "timezone"],
    "ordered_funnel": [
        "rows",
        "step_count",
        "entity_count",
        "missing_key",
        "bad_time",
        "truncated",
        "final_rate",
        "window_seconds",
    ],
    "cohort_retention": [
        "rows",
        "cohort_count",
        "entity_count",
        "missing_key",
        "bad_time",
        "observation_end",
    ],
    "pairwise_correlation": [
        "rows",
        "pair",
        "method",
        "total",
        "valid",
        "excluded",
        "r",
        "status",
        "grouped",
    ],
    "target_attainment": [
        "rows",
        "totals",
        "direction",
        "agg",
        "status",
    ],
    "direct_standardization": [
        "rows",
        "strata",
        "weights",
        "status",
    ],
    "nested_terms": ["mapping"],
    "nested_top_hits": ["mapping"],
    "top_hits_by_term": ["buckets"],
    "emotion_dist": ["items", "total"],
    "duration_percentiles": ["percentiles", "stats", "over_24h", "over_48h"],
    "elapsed_duration_audit": ["duration_totals", "duration_rules", "exclusion_rows", "time_quality_rows",
                               "month_rows", "region_rows", "category_rows", "weekday_rows",
                               "day_type_rows", "slot_rows", "flag_rows", "cross_rows"],
    "anomaly_province": ["rows", "anomalies", "province_count", "avg_rate",
                         "reference_analysis", "llm_analysis"],
    "sliding_window_warning": ["events", "params", "summary", "top_events"],
    "daily_anomaly_warning": ["events", "params", "summary", "start_date", "end_date"],
    "daily_top_problems": ["items", "params", "daily_total", "previous_total", "daily_growth_pct"],
    "multi_level_anomaly": ["rows", "series_rows", "totals", "level_count", "threshold",
                          "anomaly_count", "feedback_count"],
    "group_quality": ["rows", "bad_count"],
    "duplicate_groups": ["rows", "summary_rows", "similar_rows", "exact_rows", "exact_exclusion_rows",
                       "exact_totals", "exact_rules", "group_count", "sample_size",
                       "exact_reducible", "reduction_pct", "semantic_covered",
                       "similar_review", "similar_review_summary", "similar_evidence_rows",
                       "similar_dimension_rows", "similar_pair_samples", "similar_partition_rows",
                       "semantic_group_count", "semantic_reducible", "similar_group_count",
                       "similar_reducible", "similarity_threshold", "exact_summary_rows",
                       "theme_rows", "display_theme_rows", "all_theme_rows", "group_rows",
                       "theme_count", "total_theme_count", "fallback_theme_count", "fallback_covered_count",
                       "fallback_reducible", "covered_count", "reducible", "min_repeat", "theme_display",
                       "province_rows", "province_summary_rows", "province_overview_rows", "province_count", "province_summary_count",
                       "province_group_total", "province_reducible_total", "province_max_group_count",
                       "similar_province_rows", "similar_province_count", "fallback_provinces",
                       "fallback_count", "province_repeat_total", "province_top"],
    "history_compare": ["rows", "top_rows", "all_rows", "absent_items", "active_items",
                            "resolved_active", "top_provinces", "total_items", "unresolved_active",
                            "phrase_rows", "total_matches", "text_active_items", "theme_active_items",
                            "object_active_items", "matched_volume", "available", "source_state", "source_path", "data_gap"],
    "issue_summary": ["issues", "governance", "sample_size", "covered_count", "over24_count"],
    "low_volume_catalog": ["rows", "top_provinces", "months", "catalog_count", "low_count",
                               "province_count", "threshold"],
    "classification_matrix": ["rows", "matrix_rows", "outer_rows", "coverage_rows", "zero_rows", "zero_pairs",
                   "coverage_text", "total", "zero_count"],
    "time_slot_distribution": ["hour_rows", "period_rows", "weekday_rows", "days", "total",
                          "afternoon_count", "afternoon_pct", "afternoon_range", "friday_days",
                          "night_count", "night_pct", "night_range", "period_top",
                          "top_day_text", "top_days"],
    "period_quality": ["rows", "total"],
    "region_month": ["rows", "matrix_rows", "zero_rows", "month", "total",
                           "province_count", "top_province", "top_province_count",
                           "top_provinces"],
    "subcategory_series": ["series_rows", "mom_rows", "top_rise", "top_fall",
                      "latest_month", "month_count"],
    "group_share": ["rows", "group_rows", "fallback_rows", "group_count",
                        "excluded", "total"],
    "multidimensional_breakdown": ["rows", "detail_rows", "detail_total", "slot_summary_rows", "total"],
    "region_catalog": ["rows", "high_rows", "low_rows", "province_count", "total",
                             "average_catalog", "high_count", "high_provinces", "low_count",
                             "low_provinces", "max_catalog", "min_catalog"],
    "sample_records": ["rows", "shown", "total", "has_more"],
    "entity_scale": ["rows", "tier_rows", "month_count", "total", "total_grids",
                  "active_grids", "coverage_missing", "grid_coverage_pct",
                  "grid_staff_count", "per_capita", "per_capita_missing", "tier_text"],
    "trend_stats": ["rows", "series_rows", "growth_rows", "group_summary_rows",
                        "total", "average", "month_count", "peak", "valley", "mom_pct",
                        "anomaly_rows", "growth_threshold", "latest", "outlier_text",
                        "growth_top_rows", "growth_count", "growth_top", "growth_list", "growth_finding",
                        "level1_totals", "level1_total", "top3_share_all_pct", "latest_month",
                        "top_rise", "top_fall"],
    "topic_coverage": ["top_coverage", "emerging", "label_coverage", "covered_count", "sample_size"],
    "topic_facts": ["composition", "label_counts", "emerging", "ranked", "sample_size",
                        "fallback_labels", "over24_count"],
    "topic_assessment": ["by_problem"],
    "period_summary": ["text", "payload"],
    "root_causes": ["root_causes", "top_labels"],
    "suggestions": ["suggestions", "suggestions_items", "top_labels"],
    "checklist": ["checklist", "top_labels"],
    "top_topics": ["themes", "causes", "composition", "issues"],
    "summary_overall_analysis": ["stats", "overall_text", "hotspot_text", "region_text", "data_source_text"],
    "subcategory_regions": ["rows", "level2_count", "total"],
    "filtered_share": ["rows", "total", "hit_total", "hit_share_pct"],
    "category_concentration": ["rows", "detail_rows", "detail_total", "summary", "total"],
    "topic_hotspots": ["national_rows", "national_count", "province_rows", "province_count",
                     "national_top", "national_first_theme", "national_first_count",
                     "national_first_provinces", "national_total", "national_share",
                     "province_concentrated", "top_province", "top_province_theme",
                     "top_province_share", "top_share_province", "top_share_theme",
                     "top_share_pct", "low_share_province", "low_share_theme"],
    "subcategory_topics": ["rows", "covered_count", "covered_share", "first_count", "first_themes"],
    "subcategory_objects": ["rows", "covered_count", "covered_share", "first_objects"],
    "category_anomaly_series": ["categories", "series_rows", "totals", "anomaly_points"],
    "action_plan": ["rows", "row_count", "summaryRows", "overlapRows", "status", "complete",
                    "total", "union_covered", "overlap_rows", "coverage_pct", "receipt_count",
                    "actual_reduction", "receipt_state"],
    "region_flags": ["checks"],
    "chapter_summary": ["chapter_id", "numbers", "text", "payload"],
    "terminology_check": ["text", "dropped_terms", "checked_terms", "text_kept"],
    "configurable_daily_overall": [],
    "configurable_ranked_group": [],
    "daily_two_chapter_summary": ["target_rows", "focus_rows", "overall_text", "llm_status", "params"],
}

_DYNAMIC_OUTPUT_MODULES = frozenset({
    "result_key_join",
    "action_plan",
    "directional_contribution",
    "elapsed_duration_audit",
    "history_compare",
    "configurable_daily_overall",
    "configurable_ranked_group",
    "source_cleaning",
    "latest_key_rows",
    "lookup_reconcile",
    "filters",
    "region_flags",
})


def get_output_fields(name: str) -> list[str] | None:
    if name == "aggregate":
        return ["id", "items", "values", "total", "groups", "columns", "complete", "approximate", "sampleCounts",
                "dimensions", "measures", "units", "precision", "labels", "engine", "version", "timezone", "filtered",
                "groupCoverage", "fullMeasureTotals"]
    fields = _OUTPUT_FIELDS.get(name)
    if fields is None:
        return None
    return list(fields)


def output_shape(name: str) -> str:
    """`declared` / `dynamic` / `undeclared` —— 前端据此决定怎么标。"""
    if name == "aggregate" or name in _DYNAMIC_OUTPUT_MODULES:
        return "dynamic"
    if name in _OUTPUT_FIELDS:
        return "declared"
    return "undeclared"


_UPSTREAM_INPUTS: dict[str, list[str]] = {
    "archive_rollforward_series": ["source"],
    "result_projection": ["source"],
    "result_key_join": ["left", "right"],
    "category_concentration": ["source"],
    "rank_movement": ["current", "previous"],
    "topic_assessment": ["facts"],
    "topic_coverage": ["facts"],
    "top_topics": ["facts", "assessment"],
    "issue_summary": ["facts"],
    "region_flags": ["checks[].source"],
    "chapter_summary": ["inputs（配置自定义别名）"],
}


def get_upstream_inputs(name: str) -> list[str]:
    """这个模块需要哪些上游结果；空列表表示确实不需要。"""
    return list(_UPSTREAM_INPUTS.get(name, []))


def _repo_root() -> Path:
    return Path(__file__).resolve().parents[3]


def module_schema(name: str) -> dict[str, Any] | None:
    """返回单个 module 的 schema（含参数类型）。"""
    try:
        inst = metric_module(name)
    except Exception:
        return None
    if inst is None:
        return None

    declared = getattr(inst, "PARAM_SCHEMA", None) or {}
    keys = tuple(getattr(inst, "PARAM_KEYS", ()) or ())
    params = []
    for key in keys:
        spec = dict(declared.get(key) or _TYPE_HINTS.get(key) or {"type": "any", "desc": ""})
        spec["key"] = key
        spec.setdefault("required", False)
        field_type = _FIELD_TYPE_RULES.get((name, key))
        if field_type:
            spec["fieldType"] = field_type
        params.append(spec)
    for key, spec in declared.items():
        if key not in keys:
            item = dict(spec)
            item["key"] = key
            item.setdefault("required", False)
            params.append(item)

    return {
        "name": name,
        "params": params,
        "execution": execution_kind(name, inst),
        "engine_support": engine_support(name, inst),
        "output_fields": get_output_fields(name) or [],
        "output_shape": output_shape(name),
        "result_schema": describe(name),
        "requires_llm": metric_uses_llm({"module": name}),
        "upstream_inputs": get_upstream_inputs(name),
    }


def module_catalog() -> list[dict[str, Any]]:
    """返回所有已注册 module 的 schema 清单。"""
    names = sorted(get_metric_modules())
    out = []
    for name in names:
        schema = module_schema(name)
        if schema:
            out.append(schema)
    return out


@dataclass
class PreviewPlan:
    path: Path
    data: dict[str, Any]
    metrics: list[dict[str, Any]]
    llm_ids: set[str]
    missing: list[str]
    saved_target: dict[str, Any] | None = None

    def require_complete(self) -> None:
        if self.missing:
            raise ValueError("试跑缺少上游指标: " + ", ".join(self.missing))
        if local(self.data):
            for item in self.metrics:
                local_support(item["module"], item.get("inputs"), metric_module(item["module"]))


def preview_plan(
    profile: str,
    metric: dict[str, Any],
    *,
    profiles_dir: Path | None = None,
    profile_config: dict[str, Any] | None = None,
) -> PreviewPlan:
    """只展开目标可达的定义，保留缺失项供确认范围展示。"""
    from terminator.config.profile import _find_config_file, read_profile

    root = (profiles_dir or _repo_root() / "profiles").resolve()
    if not profile or profile in (".", "..") or any(c in profile for c in "/\\:"):
        raise ValueError("非法方案名")
    path = (root / profile).resolve()
    if path.parent != root:
        raise ValueError("方案路径越界")
    if profile_config is None:
        for part in ("data", "metrics", "report", "render", "narrative"):
            source = _find_config_file(path, part)
            if source and not source.resolve().is_relative_to(path):
                raise ValueError("方案配置文件路径越界")
        profile_config = read_profile(str(path))

    target = str(metric.get("id") or "preview")
    saved = {
        item["id"]: item for item in (profile_config.get("metrics") or {}).get("metrics", [])
        if isinstance(item, dict) and isinstance(item.get("id"), str)
    }
    plan = PreviewPlan(path, profile_config.get("data") or {}, [], set(), [], saved.get(target))
    saved[target] = {**metric, "id": target}
    graph = TopologicalSorter()
    pending = [target]
    seen: set[str] = set()
    for mid in pending:
        if mid in seen:
            continue
        seen.add(mid)
        item = saved.get(mid)
        if item is None:
            plan.missing.append(mid)
            continue
        inputs = item.get("inputs", {})
        if not isinstance(inputs, dict) or any(
            not isinstance(value, str) or not value.strip()
            for pair in inputs.items() for value in pair
        ):
            raise ValueError(f"指标 {mid} 的 inputs 必须是非空字符串之间的映射")
        if item["module"] == "duplicate_groups":
            from terminator.analysis.metrics.standalone.duplicate_exact import ExactPolicy
            from terminator.analysis.metrics.standalone.similar_review import MODE, SUMMARY, Rules

            if MODE in item or SUMMARY in item:
                Rules.parse(item, ExactPolicy.parse(item), plan.data)
            if mid == target:
                # Preview grouping without the legacy optional model interpretation.
                item = {**item, "meaning_prompt": "", "reason_prompt": ""}
        if item["module"] == "topic_hotspots":
            facts = inputs.get("facts")
            if not facts or (facts in saved and saved[facts].get("module") != "topic_facts"):
                raise ValueError("高频场景试跑需要绑定主题事实指标")
            if metric.get("module") != "chapter_summary":
                inputs = {"facts": facts}
                item = {**item, "inputs": inputs, "meaning_prompt": ""}
        if metric_uses_llm(item):
            plan.llm_ids.add(mid)
        plan.metrics.append(item)
        graph.add(mid, *inputs.values())
        pending.extend(inputs.values())
    try:
        graph.prepare()
    except CycleError as exc:
        raise ValueError("指标存在循环依赖：" + " → ".join(exc.args[1])) from exc
    if not plan.missing:
        validate_links(plan.metrics, saved)
        for item in plan.metrics:
            if item["module"] == "aggregate":
                from terminator.analysis.portable import AnalysisSpec
                from terminator.analysis.portable.query import bind

                try:
                    spec = AnalysisSpec.model_validate({k: v for k, v in item.items()
                                                       if k not in {"module", "id", "title", "desc", "inputs"}})
                    bind(spec, {"data_profile": plan.data})
                except ValueError as exc:
                    raise ValueError(f"指标 {item['id']}：{exc}") from exc
    return plan


def run_metric_preview(
    profile: str,
    metric: dict[str, Any],
    *,
    profile_config: dict[str, Any] | None = None,
    allow_llm: bool = False,
    plan: PreviewPlan | None = None,
    on_progress: ProgressCallback | None = None,
    settings: Settings | None = None,
    snapshot=None,
    summary_inputs_only: bool = False,
) -> dict[str, Any]:
    """仅执行已核对的目标及其依赖。直接调用也必须显式放行模型。"""
    from terminator.agent_core import TerminatorAgent
    from terminator.analysis.metrics.execution import execute_metrics
    from terminator.config.schema import MetricDefinition

    plan = plan or preview_plan(profile, metric, profile_config=profile_config)
    plan.require_complete()
    target = plan.metrics[0]
    mid = target["id"]
    if summary_inputs_only:
        if target["module"] != "chapter_summary" or allow_llm:
            raise ValueError("脱敏输入预览不运行章节摘要或其他模型")
        if any(getattr(metric_module(item["module"]), "REQUIRES_LLM", False) for item in plan.metrics[1:]):
            raise ValueError("上游依赖模型，无法进行不调用模型的预览")
    elif plan.llm_ids and allow_llm is not True:
        raise ValueError("试跑指标或其上游可能调用大模型，需要确认")

    agent = TerminatorAgent(settings)
    if plan.data.get("connected_read_only") is True:
        from terminator.api.profile_sources import verify_saved_source

        verify_saved_source(plan.data, agent.es)
    ctx = agent._build_context(None, None, plan.data)
    es = None if local(plan.data) else agent.es
    ctx.update(es=es, data_profile=plan.data, profile_path=str(plan.path), snapshot=snapshot)
    if es is not None:
        ctx["es_index"] = plan.data.get("es_index") or ctx.get("es_index") or agent.settings.es_index
    ctx["preview_metric_id"] = mid
    if summary_inputs_only:
        from terminator.api.chapter_summary_preview import preview_summary_inputs

        return preview_summary_inputs(target, plan.metrics[1:], es, ctx, on_progress, plan.llm_ids - {mid})
    module = metric_module(target["module"])
    if (not local(plan.data) and not target.get("inputs") and not hasattr(module, "build_analysis")
            and not getattr(module, "CONSTANT_EXPRESSION", False)
            and not getattr(module, "PREVIEW_WITHOUT_QUERY", False)):
        definition = MetricDefinition(
            id=mid, module=target["module"], inputs={},
            params={k: v for k, v in target.items() if k not in ("id", "module", "inputs")},
        )
        if metric_module(definition.module).build_query(definition, dict(ctx)) is None:
            return {"id": mid, "derived": True, "note": "该指标不直接查 ES"}
    from terminator.llm_client import preview_inference

    approved = bool(plan.llm_ids) and allow_llm is True
    with preview_inference(approved) as warnings:
        if approved and not agent.llm.is_available:
            return {"id": mid, "_error": "模型未配置，请检查服务设置后重试"}
        result = execute_metrics(es, (mid,), plan.metrics, ctx, skip_llm=not approved, **({"on_progress": on_progress} if on_progress else {}))[mid]
        if warnings:
            return {**result, "_error": "、".join(dict.fromkeys(warnings))}
        return result


def es_reachable(cfg: dict[str, Any], timeout: float = 0.6) -> bool:
    """快速探测 ES 是否可用，避免 analyze 走满连接超时。

    注意：不要用 elasticsearch 客户端的 ping()——未开 ES 时它会重试到 16 秒。
    这里只用裸 socket 握手，0.6 秒内给结论。
    """
    import socket
    from urllib.parse import urlparse

    from terminator.config.settings import get_settings

    url = get_settings().es_url
    try:
        parsed = urlparse(url)
        host = parsed.hostname or "localhost"
        port = parsed.port or (443 if parsed.scheme == "https" else 9200)
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


def analyze_profile(
    profile_path: str, *, skip_llm: bool = False, snapshot=None, on_progress: ProgressCallback | None = None,
) -> dict[str, Any]:
    """跑完整指标分析，返回 metric_id -> 归一化结果。ES 不通会抛异常。

    `skip_llm=True` 给 `/api/reports/preview` 用：调模型的指标同步等回话，
    两个就能吃掉 50 秒，用户只是想看配置对不对，不值得等。
    正式报告走 `generate_report`，那条路不传这个参数，必须跑全。
    """
    from terminator.agent_core import TerminatorAgent

    agent = TerminatorAgent()
    agent.snapshot = snapshot
    report_data = agent.analyze(profile_path=profile_path, skip_llm=skip_llm, on_progress=on_progress)
    return dict(getattr(report_data, "metric_results", {}) or {})
