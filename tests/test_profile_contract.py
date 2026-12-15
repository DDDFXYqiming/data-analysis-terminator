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
