from pathlib import Path

import yaml

from terminator.config.profile import load_report_spec


def test_legacy_sample_order_is_dynamic_without_rewriting_files(tmp_path):
    profile = tmp_path / "cloned_library"
    profile.mkdir()
    bundled = Path(__file__).resolve().parents[1] / "profiles" / "mock_library"
    report = yaml.safe_load((bundled / "report.yaml").read_text())
    summary, overview, orgs, *rest = report["chapters"]
    overview["sections"][0], overview["sections"][1] = overview["sections"][1], overview["sections"][0]
    report["chapters"] = [summary, orgs, overview, *rest]
    (profile / "data.yaml").write_text("{}")
    (profile / "metrics.yaml").write_text("{}")
    f = profile / "report.yaml"
    f.write_text(yaml.safe_dump(report, allow_unicode=True))
    source = f.read_bytes()

    spec = load_report_spec(str(profile))
    assert [(c.id, c.number, c.title) for c in spec.chapters[:3]] == [
        ("summary", 0, "摘要"), ("orgs", 1, "一、分馆与人群"), ("overview", 2, "二、总量与趋势"),
    ]
    assert spec.chapters[0].sections[0].title == "本期摘要"
    assert [
        (s.id, s.title, s.heading_title, s.legacy_title) for s in spec.chapters[2].sections[:2]
    ] == [
        ("trend", "2.1 月度趋势", "月度趋势", "1.2 月度趋势"),
        ("total", "2.2 借阅量总量概览", "借阅量总量概览", "1.1 借阅量总量概览"),
    ]
    assert "lib_total" in spec.chapters[2].sections[1].metrics
    assert f.read_bytes() == source


def test_ambiguous_author_prefix_and_explicitly_saved_titles_are_not_stripped(tmp_path):
    for name, marker, exact in [("old", None, False), ("new", "plain-v1", True)]:
        root = tmp_path / name
        root.mkdir()
        (root / "data.yaml").write_text("{}")
        (root / "metrics.yaml").write_text("{}")
        title = "1.1 借阅量总量概览" if exact else "1.1 指标口径"
        (root / "report.yaml").write_text(yaml.safe_dump({
            "heading_titles": marker,
            "chapters": [{"id": "overview", "number": 1, "title": "2026.12 盘点", "sections": [
                {"id": "total", "title": title},
            ]}],
        }, allow_unicode=True))
        ch = load_report_spec(str(root)).chapters[0]
        assert ch.title == "一、2026.12 盘点"
        assert ch.sections[0].heading_title == title
        assert ch.sections[0].title == "1.1 " + title
        assert ch.sections[0].legacy_title is None


def test_absent_chapter_number_retains_old_unnumbered_heading(tmp_path):
    (tmp_path / "data.yaml").write_text("{}")
    (tmp_path / "metrics.yaml").write_text("{}")
    (tmp_path / "report.yaml").write_text(yaml.safe_dump({
        "chapters": [
            {"id": "intro", "title": "2026.12 导语", "sections": [{"id": "intro", "title": "1.1 指标口径"}]},
            {"id": "new", "number": 9, "title": "新章节", "sections": [{"id": "new", "title": "正文"}]},
        ],
    }, allow_unicode=True))
    intro, added = load_report_spec(str(tmp_path)).chapters
    assert (intro.number, intro.title, intro.sections[0].title) == (0, "2026.12 导语", "1.1 指标口径")
    assert (added.number, added.title, added.sections[0].title) == (1, "一、新章节", "1.1 正文")
