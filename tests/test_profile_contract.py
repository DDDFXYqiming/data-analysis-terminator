from __future__ import annotations

import pytest

from terminator.config.profile import (
    data_profile,
    load_metric_requirements,
    load_narrative_spec,
    load_profile,
    load_report_spec,
    metrics_profile,
)


class TestProfileLoading:

    def test_load_profile_returns_dict(self):
        profile = load_profile()
        assert "data" in profile
        assert "metrics" in profile
        assert "report" in profile

    def test_data_profile_has_required_fields(self):
        dp = data_profile()
        assert "required_fields" in dp
        assert "field_aliases" in dp
        assert len(dp["required_fields"]) > 0
        assert len(dp["field_aliases"]) > 0

    def test_metrics_profile_has_metrics_list(self):
        mp = metrics_profile()
        assert "metrics" in mp
        assert len(mp["metrics"]) > 0

    def test_each_metric_has_id_and_module(self):
        mp = metrics_profile()
        for m in mp["metrics"]:
            assert "id" in m, f"Metric missing id: {m}"
            assert "module" in m, f"Metric {m.get('id')} missing module"


class TestReportSpec:

    def test_load_report_spec(self):
        spec = load_report_spec()
        assert spec.id is not None
        assert len(spec.chapters) > 0

    def test_chapters_have_sections(self):
        spec = load_report_spec()
        for chapter in spec.chapters:
            assert len(chapter.sections) > 0, f"Chapter {chapter.id} has no sections"

    def test_markdown_outputs_not_empty(self):
        spec = load_report_spec()
        assert len(spec.markdown_outputs) > 0

    def test_section_metrics_reference_valid(self):
        from terminator.config.profile import metrics_profile

        mp = metrics_profile()
        valid_ids = {m["id"] for m in mp.get("metrics", [])}

        spec = load_report_spec()
        for chapter in spec.chapters:
            for section in chapter.sections:
                for metric_id in section.metrics:
                    assert metric_id in valid_ids, (
                        f"Section {section.id} references unknown metric: {metric_id}"
                    )


class TestNarrativeSpec:

    def test_load_narrative_spec(self):
        spec = load_narrative_spec()
        assert spec is not None

    def test_chapter_ids_match_report(self):
        from terminator.config.profile import load_report_spec

        report_spec = load_report_spec()
        narrative_spec = load_narrative_spec()

        if narrative_spec.chapters:
            report_chapter_ids = {ch.id for ch in report_spec.chapters}
            for ch_id in narrative_spec.chapters:
                assert ch_id in report_chapter_ids, f"narrative.json chapter {ch_id} not in report.json"


@pytest.mark.parametrize("name", ["mock_library", "mock_cafe", "mock_gameops"])
def test_sample_metrics_follow_report_chapters(name):
    from terminator.api.app import PROFILES_DIR, _build_mock_report_data

    path = str(PROFILES_DIR / name)
    expected = load_metric_requirements(path).by_chapter
    assert expected and any(expected.values())
    report = _build_mock_report_data(path)
    for chapter, metrics in expected.items():
        assert tuple(report.raw[chapter]) == metrics
        for metric in metrics:
            assert report.raw[chapter][metric] == report.metric_results[metric]


# Frozen v1.6.238 cohort: these native modules pre-date the explicit-declaration
# check. Do not add new IDs here. An existing ID exits the exception by gaining
# a shared implementation/adapter, or by declaring ES_ONLY = True in its module.
_V1238_IMPLICIT_NATIVE = frozenset({
    "action_plan",
    "anomaly_province",
    "category_anomaly_series",
    "category_concentration",
    "chapter_summary",
    "checklist",
    "classified_distribution",
    "cohort_retention",
    "configurable_daily_overall",
    "configurable_ranked_group",
    "daily_anomaly_warning",
    "daily_top_problems",
    "daily_two_chapter_summary",
    "duration_percentiles",
    "emotion_dist",
    "entity_scale",
    "group_quality",
    "group_share",
    "history_compare",
    "issue_summary",
    "low_volume_catalog",
    "multi_level_anomaly",
    "multidimensional_breakdown",
    "nested_terms",
    "nested_top_hits",
    "ordered_funnel",
    "pairwise_correlation",
    "period_quality",
    "period_summary",
    "region_catalog",
    "region_month",
    "root_causes",
    "sliding_window_warning",
    "stats_range",
    "subcategory_objects",
    "subcategory_regions",
    "subcategory_series",
    "suggestions",
    "summary_overall_analysis",
    "terminology_check",
    "time_slot_distribution",
    "top_hits_by_term",
    "top_topics",
    "topic_assessment",
})
assert len(_V1238_IMPLICIT_NATIVE) == 44


def _assert_engine_support_declared(modules):
    from terminator.analysis.portable.derived import LOCAL_FACTS_ONLY
    from terminator.analysis.portable.legacy import LOCAL_ADAPTERS
    from terminator.analysis.portable.legacy_scope import note
    from terminator.analysis.portable.runtime import execution_kind

    missing, conflicts, invalid = [], [], []
    for name, module in sorted(modules.items()):
        shared = (
            execution_kind(name, module) != "elasticsearch"
            or name in LOCAL_ADAPTERS
            or name in LOCAL_FACTS_ONLY
            or note(name) is not None
        )
        es_only = getattr(module, "ES_ONLY", False)
        if es_only is not False and es_only is not True:
            invalid.append(name)
        elif es_only and shared:
            conflicts.append(name)
        elif not (es_only or shared or name in _V1238_IMPLICIT_NATIVE):
            missing.append(name)
    issues = []
    if missing:
        issues.append("Missing engine declarations (use an explicit local path or ES_ONLY = True): " + ", ".join(missing))
    if conflicts:
        issues.append("ES_ONLY conflicts with an existing local execution path: " + ", ".join(conflicts))
    if invalid:
        issues.append("ES_ONLY must be boolean: " + ", ".join(invalid))
    assert not issues, "; ".join(issues)


def test_registered_metrics_have_an_explicit_path_or_frozen_native_exception():
    from terminator.analysis.metrics._registry import get_metric_modules

    _assert_engine_support_declared(get_metric_modules())


def test_new_metric_must_declare_a_capability_and_name_missing_ids():
    class NewMetric:
        pass

    with pytest.raises(AssertionError, match="Missing engine declarations.*new_undeclared_metric"):
        _assert_engine_support_declared({"new_undeclared_metric": NewMetric()})

    with pytest.raises(AssertionError, match="ES_ONLY must be boolean.*new_undeclared_metric"):
        NewMetric.ES_ONLY = "yes"
        _assert_engine_support_declared({"new_undeclared_metric": NewMetric()})

    NewMetric.ES_ONLY = True
    _assert_engine_support_declared({"new_undeclared_metric": NewMetric()})


def test_explicit_local_path_cannot_also_claim_to_be_es_only():
    class NewPortableMetric:
        def build_analysis(self, definition):
            from terminator.analysis.portable.definition import AnalysisSpec, Measure

            return AnalysisSpec(measures=[Measure(key="records", op="count")])

    _assert_engine_support_declared({"new_portable_metric": NewPortableMetric()})
    NewPortableMetric.ES_ONLY = True
    with pytest.raises(AssertionError, match="ES_ONLY conflicts.*new_portable_metric"):
        _assert_engine_support_declared({"new_portable_metric": NewPortableMetric()})

    class AmbiguousDerived:
        DIRECT_LOCAL_ACCESS = True

    # A flag without an execution/derived declaration cannot admit local work.
    with pytest.raises(AssertionError, match="Missing engine declarations.*new_ambiguous_derived"):
        _assert_engine_support_declared({"new_ambiguous_derived": AmbiguousDerived()})
