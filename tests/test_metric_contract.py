from __future__ import annotations

import pytest

from terminator.analysis.metrics import get_metric_modules, metric_module
from terminator.config.schema import MetricDefinition

EXPECTED_MODULES = [
    "anomaly_province",
    "checklist",
    "classified_distribution",
    "configurable_daily_overall",
    "configurable_ranked_group",
    "count_total",
    "daily_anomaly_warning",
    "daily_top_problems",
    "daily_two_chapter_summary",
    "date_histogram",
    "date_histogram_nested",
    "date_range",
    "multi_level_anomaly",
    "category_anomaly_series",
    "chapter_summary",
    "multidimensional_breakdown",
    "group_quality",
    "duplicate_groups",
    "group_share",
    "history_compare",
    "top_topics",
    "issue_summary",
    "subcategory_objects",
    "subcategory_regions",
    "subcategory_series",
    "low_volume_catalog",
    "classification_matrix",
    "time_slot_distribution",
    "filtered_share",
    "action_plan",
    "period_quality",
    "region_catalog",
    "region_flags",
    "region_month",
    "category_concentration",
    "sample_records",
    "entity_scale",
    "period_summary",
    "topic_assessment",
    "topic_coverage",
    "topic_facts",
    "trend_stats",
    "duration_percentiles",
    "emotion_dist",
    "filter_count",
    "filters",
    "monthly_comparison",
    "nested_terms",
    "nested_top_hits",
    "root_causes",
    "sliding_window_warning",
    "stats_range",
    "suggestions",
    "summary_overall_analysis",
    "terms_distribution",
    "terms_nested",
    "top_hits_by_term",
]


class TestMetricRegistry:

    def test_all_modules_registered(self):
        modules = get_metric_modules()
        for module_id in EXPECTED_MODULES:
            assert module_id in modules, f"Module {module_id} not registered"

    def test_module_count(self):
        modules = get_metric_modules()
        missing = [m for m in EXPECTED_MODULES if m not in modules]
        assert not missing, f"这些模块从注册表消失了: {missing}"
        assert len(modules) >= len(EXPECTED_MODULES)

    def test_metric_module_function(self):
        for module_id in EXPECTED_MODULES:
            mod = metric_module(module_id)
            assert mod.module == module_id

    def test_unknown_module_raises(self):
        with pytest.raises(ValueError, match="Unknown metric module"):
            metric_module("nonexistent_module")


class TestMetricBuildQuery:

    def _make_definition(self, module_id: str, params: dict = None) -> MetricDefinition:
        return MetricDefinition(
            id=f"test_{module_id}",
            module=module_id,
            params=params or {},
        )

    def _make_context(self) -> dict:
        return {"query": {"match_all": {}}}

    def test_count_total_query(self):
        mod = metric_module("count_total")
        defn = self._make_definition("count_total")
        query = mod.build_query(defn, self._make_context())
        assert query["size"] == 0
        assert "query" in query

    def test_terms_distribution_query(self):
        mod = metric_module("terms_distribution")
        defn = self._make_definition("terms_distribution", {"field": "category", "size": 50})
        query = mod.build_query(defn, self._make_context())
        assert query["size"] == 0
        assert "aggs" in query

    def test_standalone_modules_have_no_aggs(self):
        mod = metric_module("sliding_window_warning")
        defn = self._make_definition("sliding_window_warning", {"fetch_size": 100})
        query = mod.build_query(defn, self._make_context())
        assert query["size"] > 0
        assert "aggs" not in query


class TestMetricNormalize:

    def _make_definition(self, module_id: str, params: dict = None) -> MetricDefinition:
        return MetricDefinition(
            id=f"test_{module_id}",
            module=module_id,
            params=params or {},
        )

    def test_count_total_normalize(self):
        mod = metric_module("count_total")
        defn = self._make_definition("count_total")
        response = {"hits": {"total": {"value": 100}}}
        result = mod.normalize(defn, response, {})
        assert result["id"] == "test_count_total"
        assert result["total"] == 100

    def test_terms_distribution_normalize(self):
        mod = metric_module("terms_distribution")
        defn = self._make_definition("terms_distribution")
        response = {
            "aggregations": {
                "test_terms_distribution": {
                    "buckets": [
                        {"key": "A", "doc_count": 10},
                        {"key": "B", "doc_count": 5},
                    ]
                }
            }
        }
        result = mod.normalize(defn, response, {})
        assert result["id"] == "test_terms_distribution"
        assert len(result["items"]) == 2
        assert result["items"][0]["key"] == "A"
        assert result["items"][0]["count"] == 10

