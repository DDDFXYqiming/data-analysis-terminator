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


def test_unlisted_legacy_structure_cleans_chapter_and_section_numbering(tmp_path):
    for marker in (None, "plain-v1"):
        root = tmp_path / (marker or "old")
        root.mkdir()
        (root / "data.yaml").write_text("{}")
        (root / "metrics.yaml").write_text("{}")
        sections = [
            {"id": "totals", "title": "（一）全网总量与月度趋势", "metrics": ["metric1"]},
            {"id": "categories", "title": "(二) 分类结构（一级）"},
            {"id": "amount", "title": "1.3 万元本期支出"},
            {"id": "date", "title": "2026.12 工单"},
        ]
        report = {"heading_titles": marker, "chapters": [
            {"id": "intro", "title": "（一）保留的摘要内容", "sections": [{"id": "s", "title": "（一）不编号"}]},
            {"id": "all", "title": "一、整体情况", "number": 1, "sections": sections},
            {"id": "topics", "title": "二、TOP问题深度分析", "number": 2, "sections": [
                {"id": "overview", "title": "2.1 工单内容全景总结"},
                {"id": "stats", "title": "2.2 工单分类统计"},
                {"id": "brand", "title": "3M 备件"},
            ]},
        ]}
        file = root / "report.yaml"
        file.write_text(yaml.safe_dump(report, allow_unicode=True))
        before = file.read_bytes()
        intro, overview, topics = load_report_spec(str(root)).chapters
        assert intro.title == "（一）保留的摘要内容" and intro.sections[0].title == "（一）不编号"
        assert (overview.title, overview.heading_title, overview.legacy_title) == ("一、整体情况", "整体情况", "一、整体情况")
        assert [(s.id, s.title, s.heading_title, s.legacy_title) for s in overview.sections] == [
            ("totals", "1.1 全网总量与月度趋势", "全网总量与月度趋势", "（一）全网总量与月度趋势"),
            ("categories", "1.2 分类结构（一级）", "分类结构（一级）", "(二) 分类结构（一级）"),
            ("amount", "1.3 1.3 万元本期支出", "1.3 万元本期支出", None),
            ("date", "1.4 2026.12 工单", "2026.12 工单", None),
        ]
        assert topics.title == "二、TOP问题深度分析"
        assert [s.title for s in topics.sections] == ["2.1 工单内容全景总结", "2.2 工单分类统计", "2.3 3M 备件"]
        assert overview.sections[0].metrics == ("metric1",)
        assert file.read_bytes() == before


def test_recently_saved_author_text_never_migrates_and_plain_v1_requires_corroboration():
    from terminator.config.profile import report_spec_from_profile

    report = {"chapters": [{"id": "own", "number": 1, "title": "一、作者原稿", "sections": [
        {"id": "a", "title": "（一）带引号的原标题"},
    ]}]}
    for marker in ("plain-v1", "plain-v2"):
        first = report_spec_from_profile({"report": {**report, "heading_titles": marker}}).chapters[0]
        assert first.heading_title == "一、作者原稿"
        assert first.sections[0].heading_title == "（一）带引号的原标题"
        assert first.legacy_title is None and first.sections[0].legacy_title is None
    report["chapters"][0]["sections"].append({"id": "b", "title": "（二）另一个作者标题"})
    current = report_spec_from_profile({"report": {**report, "heading_titles": "plain-v2"}}).chapters[0]
    assert [s.heading_title for s in current.sections] == ["（一）带引号的原标题", "（二）另一个作者标题"]


def test_legacy_lone_chinese_section_and_non_ordinals():
    from terminator.config.profile import report_spec_from_profile

    data = {"report": {"chapters": [{"id": "count", "number": 1, "title": "2026 年经营概览", "sections": [
        {"id": "key", "title": "（一）工单统计"},
        {"id": "amount", "title": "1.2 万元本期支出"},
        {"id": "ratio", "title": "1.3 % 退货率"},
    ]}]}}
    first = report_spec_from_profile(data).chapters[0]
    assert first.title == "一、2026 年经营概览"
    assert [s.heading_title for s in first.sections] == ["工单统计", "1.2 万元本期支出", "1.3 % 退货率"]
