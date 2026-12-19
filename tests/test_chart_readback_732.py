from types import SimpleNamespace

import pytest

from terminator.render.artifact_readback import prepare_artifacts, read_artifacts
from terminator.render.html_report import _embed_metric_charts
from terminator.render.publication import markdown_layout
from terminator.render.table_section import render_table_section
from terminator.report_findings import recorded_review, summarize


def config(*, numbering=False, brief=False):
    chart = {"type": "chart", "title": "分类图", "metric": "m", "rows": "items",
             "chart_type": "bar", "label": "category", "value": "count", "limit": 2, "verify_chart_data": True}
    section = SimpleNamespace(id="s", title="分类检查", renderer="table_section")
    specs = SimpleNamespace(chapters=[SimpleNamespace(id="c", sections=[section])],
                            markdown_outputs=[SimpleNamespace(key="md", chapter_id=None)],
                            html_outputs=[SimpleNamespace(key="html", chapter_id=None)],
                            docx_outputs=[SimpleNamespace(key="docx", chapter_id=None)])
    profile = {"render": {"content_templates": {"sections": {"s": {"blocks": [chart]}}},
                          "docx": {"numbering": {"enabled": numbering, "figure_prefix": "插图"}},
                          "markdown": {"layout": "brief" if brief else "report"}}}
    values = {"items": [{"category": "零类", "count": 0}, {"category": "乙类", "count": 1234.25},
                       {"category": "丙类", "count": 5}]}
    report = {"metric_results": {"m": values}, "raw": {"c": {"m": values}}}
    return profile, specs, report, chart


def files(tmp_path, *, caption="分类图", markdown_title="分类图"):
    md, html, docx = (tmp_path / f"test.{ext}" for ext in ("md", "html", "docx"))
    md.write_text(f"**{markdown_title}**\n\n| 项目 | 数值 | 相对规模（绝对值） |\n| --- | --- | --- |\n"
                  "| 零类 | 0 | |\n| 乙类 | 1,234.25 | ▰ |\n", encoding="utf-8")
    html.write_text(f'<meta charset="utf-8"><figure class="chart-card"><img alt="{caption}">'
                    '<figcaption><details><summary>查看图中数据</summary><ul>'
                    '<li><span>零类</span><b>0</b></li><li><span>乙类</span><b>1,234.25</b></li>'
                    '</ul></details></figcaption></figure>', encoding="utf-8")
    docx.write_bytes(b"deliberately opaque; image is not parsed")
    return {"markdown": {"md": md}, "html": {"html": html}, "docx": {"docx": docx}}


def test_actual_points_are_frozen_and_read_back_and_word_is_not_certified(tmp_path):
    profile, spec, report, _ = config(numbering=True)
    paths = files(tmp_path, markdown_title="插图 1-1 分类图")
    plan = prepare_artifacts(profile, spec, report)
    report["metric_results"]["m"]["items"][0]["count"] = 17
    result = read_artifacts(plan, paths)
    assert [(it["format"], it["status"], it["rows"]) for it in result] == [
        ("markdown", "verified", 2), ("html", "verified", 2), ("docx", "manual", 0)]
    assert all(it["kind"] == "chart" for it in result)
    receipt = summarize({}, {}, result)
    assert recorded_review({"mock": False, "finding_review": receipt}) == receipt
    assert "零类" not in repr(receipt) and "1234.25" not in repr(receipt)


def test_tampering_zero_and_data_order_only_downgrades_the_affected_file(tmp_path):
    profile, spec, report, _ = config()
    paths = files(tmp_path)
    plan = prepare_artifacts(profile, spec, report)
    html = paths["html"]["html"]
    original = html.read_text(encoding="utf-8")
    html.write_text(original.replace(">0</b>", ">9</b>"), encoding="utf-8")
    results = read_artifacts(plan, paths)
    assert [it["status"] for it in results] == ["verified", "mismatch", "manual"]
    assert results[1]["reason"] == "第 1 个可读数据点的数值不同"
    html.write_text(original, encoding="utf-8")
    md = paths["markdown"]["md"]
    lines = md.read_text(encoding="utf-8").splitlines()
    lines[-2], lines[-1] = lines[-1], lines[-2]
    md.write_text("\n".join(lines) + "\n", encoding="utf-8")
    results = read_artifacts(plan, paths)
    assert [it["status"] for it in results] == ["mismatch", "verified", "manual"]
    assert results[0]["reason"] == "第 1 个可读数据点的标签或顺序不同"


def test_missing_reader_data_and_ambiguous_names_are_not_verified(tmp_path):
    profile, spec, report, _ = config()
    paths = files(tmp_path)
    plan = prepare_artifacts(profile, spec, report)
    html = paths["html"]["html"]
    original = html.read_text(encoding="utf-8")
    html.write_text(original + original, encoding="utf-8")
    assert read_artifacts(plan, paths)[1]["status"] == "manual"
    html.write_text(original[:original.index("<figcaption>")] + "</figure>", encoding="utf-8")
    assert read_artifacts(plan, paths)[1]["status"] == "mismatch"
    md = paths["markdown"]["md"]
    md.unlink()
    assert read_artifacts(plan, paths)[0]["status"] == "mismatch"


@pytest.mark.parametrize("patch", [{"chart_type": "pie"}, {"chart_options": {"value_order": "asc"}},
    {"rows": None}, {"chart_annotation": {"points": []}}, {"value": ["count", "other"]},
    {"label": "some.path"}, {"limit": -1}, {"title": "{category}"}])
def test_unsupported_bindings_are_marked_manual(patch):
    profile, spec, report, chart = config()
    chart.update(patch)
    plan = prepare_artifacts(profile, spec, report)
    assert not plan.charts
    assert [(it["kind"], it["format"], it["status"]) for it in plan.checks] == [("chart", "binding", "manual")]


@pytest.mark.parametrize("change", [{"category": "零类"}, {"count": None}, {"count": "0"},
                                  {"count": True}, {"count": 9999999999999999}])
def test_labels_and_values_need_unambiguous_direct_source_data(change):
    profile, spec, report, _ = config()
    report["metric_results"]["m"]["items"][1].update(change)
    plan = prepare_artifacts(profile, spec, report)
    assert not plan.charts and plan.checks[0]["status"] == "manual"


def test_default_does_not_add_captions_or_rows_and_brief_is_manual(tmp_path):
    profile, spec, report, chart = config(brief=True)
    paths = files(tmp_path)
    assert read_artifacts(prepare_artifacts(profile, spec, report), paths)[0]["status"] == "manual"
    chart["verify_chart_data"] = False
    assert read_artifacts(prepare_artifacts(profile, spec, report), paths) == []
    section = spec.chapters[0].sections[0]
    block_config = profile["render"]["content_templates"]
    assert "**分类图**" not in render_table_section(report, {}, section, block_config)
    chart["verify_chart_data"] = True
    rendered = render_table_section(report, {}, section, block_config)
    assert "**分类图**" in rendered
    paths["markdown"]["md"].write_text(markdown_layout(rendered, report["raw"], "report", ""), encoding="utf-8")
    block_config["_output_target"] = "html"
    placeholder = "m|items|category|count|bar|分类图|2|strict_rows=1"
    paths["html"]["html"].write_text('<meta charset="utf-8">' + _embed_metric_charts(
        f'<div class="chart-placeholder">[图表] {placeholder}</div>', report["raw"], tmp_path), encoding="utf-8")
    profile["render"]["markdown"]["layout"] = "report"
    assert [it["status"] for it in read_artifacts(prepare_artifacts(profile, spec, report), paths)] == [
        "verified", "verified", "manual"]
