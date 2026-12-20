from __future__ import annotations

from typing import Any


_METRIC_MODULES: dict[str, Any] | None = None


def _discover_modules() -> dict[str, Any]:
    modules = {}

    from terminator.analysis.metrics.standard import aggregate, count_total
    from terminator.analysis.metrics.standard import terms_distribution
    from terminator.analysis.metrics.standard import nested_terms
    from terminator.analysis.metrics.standard import date_histogram
    from terminator.analysis.metrics.standard import date_histogram_nested
    from terminator.analysis.metrics.standard import classified_distribution
    from terminator.analysis.metrics.standard import monthly_comparison
    from terminator.analysis.metrics.standard import duration_percentiles
    from terminator.analysis.metrics.standard import date_range
    from terminator.analysis.metrics.standard import filter_count
    from terminator.analysis.metrics.standard import terms_nested
    from terminator.analysis.metrics.standard import stats_range
    from terminator.analysis.metrics.standard import filters
    from terminator.analysis.metrics.standard import top_hits_by_term
    from terminator.analysis.metrics.standard import nested_top_hits

    for mod in [
        aggregate, count_total, terms_distribution, nested_terms,
        date_histogram, date_histogram_nested,
        classified_distribution, monthly_comparison,
        duration_percentiles, date_range, filter_count,
        terms_nested, stats_range, filters,
        top_hits_by_term, nested_top_hits,
    ]:
        instance = mod.Module()
        modules[instance.module] = instance

    from terminator.analysis.metrics.standalone import emotion_dist
    from terminator.analysis.metrics.standalone import sliding_window_warning
    from terminator.analysis.metrics.standalone import daily_top_problems
    from terminator.analysis.metrics.standalone import daily_anomaly_warning
    from terminator.analysis.metrics.standalone import daily_two_chapter_summary
    from terminator.analysis.metrics.standalone import configurable_daily_overall
    from terminator.analysis.metrics.standalone import configurable_ranked_group
    from terminator.analysis.metrics.standalone import summary_overall_analysis
    from terminator.analysis.metrics.standalone import anomaly_province
    from terminator.analysis.metrics.standalone import root_causes
    from terminator.analysis.metrics.standalone import checklist
    from terminator.analysis.metrics.standalone import suggestions
    from terminator.analysis.metrics.standalone import duplicate_groups, elapsed_duration_audit
    from terminator.analysis.metrics.standalone import period_summary
    from terminator.analysis.metrics.standalone import topic_facts
    from terminator.analysis.metrics.standalone import topic_assessment
    from terminator.analysis.metrics.standalone import top_topics
    from terminator.analysis.metrics.standalone import topic_coverage
    from terminator.analysis.metrics.standalone import issue_summary
    from terminator.analysis.metrics.standalone import trend_stats
    from terminator.analysis.metrics.standalone import entity_geography, entity_scale
    from terminator.analysis.metrics.standalone import region_catalog
    from terminator.analysis.metrics.standalone import classification_matrix
    from terminator.analysis.metrics.standalone import multi_level_anomaly
    from terminator.analysis.metrics.standalone import sample_records, source_detail
    from terminator.analysis.metrics.standalone import period_quality
    from terminator.analysis.metrics.standalone import group_quality
    from terminator.analysis.metrics.standalone import history_compare
    from terminator.analysis.metrics.standalone import low_volume_catalog
    from terminator.analysis.metrics.standalone import time_slot_distribution
    from terminator.analysis.metrics.standalone import category_anomaly_series
    from terminator.analysis.metrics.standalone import action_plan
    from terminator.analysis.metrics.standalone import topic_hotspots
    from terminator.analysis.metrics.standalone import subcategory_topics
    from terminator.analysis.metrics.standalone import subcategory_objects
    from terminator.analysis.metrics.standalone import chapter_summary
    from terminator.analysis.metrics.standalone import terminology_check
    from terminator.analysis.metrics.standalone import subcategory_regions
    from terminator.analysis.metrics.standalone import filtered_share
    from terminator.analysis.metrics.standalone import category_concentration
    from terminator.analysis.metrics.standalone import region_month
    from terminator.analysis.metrics.standalone import subcategory_month_series
    from terminator.analysis.metrics.standalone import group_share
    from terminator.analysis.metrics.standalone import multidimensional_breakdown
    from terminator.analysis.metrics.standalone import region_flags
    from terminator.analysis.metrics.standalone import period_decomposition
    from terminator.analysis.metrics.standalone import pairwise_correlation
    from terminator.analysis.metrics.standalone import ordered_funnel, entry_channel_funnel, event_retention
    from terminator.analysis.metrics.standalone import cohort_retention
    from terminator.analysis.metrics.standalone import target_attainment
    from terminator.analysis.metrics.standalone import direct_standardization, directional_contribution, cumulative_contribution
    from terminator.analysis.metrics.standalone import monthly_target_comparison, rank_correlation, result_key_join, result_projection

    for mod in [
        emotion_dist,
        sliding_window_warning,
        daily_top_problems,
        daily_anomaly_warning,
        daily_two_chapter_summary,
        configurable_daily_overall,
        configurable_ranked_group,
        summary_overall_analysis,
        anomaly_province,
        root_causes,
        checklist,
        suggestions,
        duplicate_groups,
        elapsed_duration_audit,
        period_summary,
        topic_facts,
        topic_assessment,
        top_topics,
        topic_coverage,
        issue_summary,
        trend_stats,
        entity_geography, entity_scale,
        region_catalog,
        classification_matrix,
        multi_level_anomaly,
        sample_records, source_detail,
        period_quality,
        group_quality,
        history_compare,
        low_volume_catalog,
        time_slot_distribution,
        subcategory_regions,
        filtered_share,
        category_concentration,
        region_month,
        subcategory_month_series,
        group_share,
        multidimensional_breakdown,
        topic_hotspots,
        subcategory_topics,
        subcategory_objects,
        category_anomaly_series,
        action_plan,
        region_flags,
        chapter_summary,
        terminology_check,
        period_decomposition,
        pairwise_correlation,
        target_attainment,
        direct_standardization,
        directional_contribution,
        cumulative_contribution,
        monthly_target_comparison,
        rank_correlation,
        result_projection,
        result_key_join,
        ordered_funnel,
        entry_channel_funnel,
        event_retention,
        cohort_retention,
    ]:
        instance = mod.Module()
        modules[instance.module] = instance

    from terminator.analysis.metrics.standalone.calendar_series import CalendarSeries, MODES

    for mode in MODES:
        modules[mode] = CalendarSeries(mode)

    from terminator.analysis.metrics.standalone.group_ranking import WithinGroupRank, RankMovement

    for rank_module in (WithinGroupRank(), RankMovement()):
        modules[rank_module.module] = rank_module

    from terminator.analysis.metrics.standalone.archive_rollforward_series import Module as ArchiveRollforwardSeries

    archive_series = ArchiveRollforwardSeries()
    modules[archive_series.module] = archive_series

    from terminator.analysis.metrics.standalone import pivot_matrix

    modules["pivot_matrix"] = pivot_matrix.Module()
    from terminator.analysis.metrics.standalone.scope_metrics import ScopeShare, ObjectConversion

    for scoped in (ScopeShare(), ObjectConversion()):
        modules[scoped.module] = scoped
    from terminator.analysis.metrics.standalone.formulas import MetricFormula, RowCalculation

    for f in (MetricFormula(), RowCalculation("row_formula"), RowCalculation("case_calculation")):
        modules[f.module] = f

    from terminator.analysis.metrics.standalone.link_metrics import SourceKeyAudit, LookupReconcile

    from terminator.analysis.metrics.standalone.latest_key_rows import LatestKeyRows
    from terminator.analysis.metrics.standalone.quality_columns import ColumnQuality

    from terminator.analysis.metrics.standalone.explicit_distinct import ExplicitDistinct

    from terminator.analysis.metrics.standalone.source_cleaning import SourceCleaning

    from terminator.analysis.metrics.standalone.classification_review import ClassificationReview

    for link in (SourceKeyAudit(), LookupReconcile(), LatestKeyRows(), ColumnQuality(), ExplicitDistinct(), SourceCleaning(),
                 ClassificationReview()):
        modules[link.module] = link

    from terminator.analysis.metrics.standalone.expected_group_coverage import Module as ExpectedGroupCoverage

    from terminator.analysis.metrics.standalone.auxiliary_evidence import Module as AuxiliaryEvidence

    evidence = AuxiliaryEvidence()
    modules[evidence.module] = evidence

    coverage = ExpectedGroupCoverage()
    modules[coverage.module] = coverage
    return modules


def get_metric_modules() -> dict[str, Any]:
    global _METRIC_MODULES
    if _METRIC_MODULES is None:
        _METRIC_MODULES = _discover_modules()
    return _METRIC_MODULES


METRIC_MODULES = get_metric_modules


def metric_module(module_id: str) -> Any:
    modules = get_metric_modules()
    if module_id not in modules:
        raise ValueError(f"Unknown metric module: {module_id}. Registered: {list(modules.keys())}")
    return modules[module_id]


UNIVERSAL_PARAMS = ("scope",)


def param_warnings(metrics_config: list[dict[str, Any]]) -> list[str]:
    warnings: list[str] = []
    for item in metrics_config:
        module_name = str(item.get("module") or "")
        metric_id = str(item.get("id") or "")
        try:
            module = metric_module(module_name)
        except Exception:
            continue
        allowed = set(getattr(module, "PARAM_KEYS", ())) | set(UNIVERSAL_PARAMS)
        unknown = sorted(key for key in item if key not in ("id", "module", "inputs") and key not in allowed)
        if unknown:
            warnings.append("metric %s (%s) 含未声明参数: %s" % (metric_id, module_name, ", ".join(unknown)))
    return warnings
