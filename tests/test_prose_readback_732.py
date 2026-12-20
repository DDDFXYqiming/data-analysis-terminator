import re

import pytest
import yaml
from docx import Document
from docx.oxml.ns import qn
from lxml import html

from terminator.config import load_profile, load_report_spec
from terminator.render.docx_report import render_all_docx
from terminator.render.html_report import render_all_html
from terminator.render.markdown import render_all_markdown
from terminator.render.artifact_readback import prepare_artifacts, read_artifacts
from terminator.render.prose_anchors import publishing
from terminator.report_findings import recorded_review, summarize

def render_files(tmp_path, root, data):
    return {
        "markdown": render_all_markdown(data, {}, tmp_path / "md", str(root)),
        "html": render_all_html(data, {}, tmp_path / "html", str(root)),
        "docx": render_all_docx(data, {}, tmp_path / "word", str(root)),
    }


def fixture(tmp_path, *, grouped=False):
    root = tmp_path / "profile"
    root.mkdir()
    report = {"title": "合成专题交付", "chapters": [
        {"id": "overview", "title": "总体核对", "number": 1, "sections": [
          {"id": "ordinary", "title": "名次核对", "renderer": "table_section", "metrics": []}]}],
        "outputs": {fmt: [{"key": fmt, "filename": f"full.{ext}"},
                          {"key": f"{fmt}_ch", "chapter": "overview", "filename": f"chapter.{ext}"}]
                    for fmt, ext in (("markdown","md"),("html","html"),("docx","docx"))}}
    profile = {"docx": {"preset": "formal"}, "content_templates": {
        "chapter_overviews": {"overview": "全量 {full.total}条。"}, "sections": {"ordinary": {}}}}
    metrics = {"full": {"total": 100, "zero": 0, "empty": None}, "rank": {"items": [{"pct":40}]}}
    raw = {"metric_results": metrics, "raw": {"overview": metrics}, "date_range": ("2026-01-01","2026-03-31")}
    profile["docx"]["table"] = {"segment_rows": 5, "repeat_table_context": True}
    cols = [{"key": "name", "label": "类别"}, {"key": "count", "label": "件数", "format": "int"}]
    if grouped:
        cols[1]["header_group"] = "事实"
    blocks = [
        {"type": "text", "text": "{full::total}条为统计全量，合法空 {full::empty}%，真零 {full::zero:pct}%。"},
        {"type": "scope", "text": "展现全量 {full::total}条。"},
        {"type": "template", "text": "此处取数 {full::total}条。"},
        {"type": "findings", "metric": "full", "paragraph": True, "items": [
            {"text": "结合当前总量 {total}条与命中 {rank::items.0.pct}条。{text}"},
            {"text": "与前段独立的另值 {full::zero}条。"}]},
        {"type": "table", "title": "演示统计表", "metric": "table", "rows": "items",
         "columns": cols, "limit_unbounded": True,
         "lead": "表前 {full::total}条。", "note": "表下证实 {rank::items.0.pct}条。",
         "tail": "表末 {full::zero}条。"},
        {"type": "chart", "title": "趋势甲", "metric": "table", "rows": "items",
         "label": "name", "value": "count", "note": "图下采用 {full::total}条。"},
        {"type": "text", "text": "另一处相同值 100条，不能冒充绑定标记。"},
    ]
    profile["content_templates"]["sections"]["ordinary"]["blocks"] = blocks
    for kind, part in (("data", {"adapter":"raw"}), ("report", report), ("render", profile), ("metrics", {"metrics":[]})):
        (root / f"{kind}.yaml").write_text(yaml.safe_dump(part, allow_unicode=True), encoding="utf-8")
    results = raw["metric_results"]
    results["full"].update(text="这是模型的解释。", _finding_status="complete")
    results["table"] = {"items": [{"name": f"甲{i}", "count": i} for i in range(12)]}
    return root, load_report_spec(str(root)), raw


def checked(plan, paths):
    return [r for r in read_artifacts(plan, paths) if r.get("kind") == "prose"]


@pytest.mark.parametrize("grouped", [False, True])
def test_prose_freezes_both_sources_and_reads_actual_document_without_changing_visible_text(tmp_path, grouped):
    root, spec, data = fixture(tmp_path, grouped=grouped)
    plan = prepare_artifacts(load_profile(str(root)), spec, data)
    assert len(plan.prose) == 9
    with publishing(plan.prose):
        paths = render_files(tmp_path / "anchored", root, data)
    plain = render_files(tmp_path / "plain", root, data)
    output = checked(plan, paths)
    assert len(output) == 9 * 6 and {r["status"] for r in output} == {"verified"}, output
    assert {r["status"] for r in checked(plan, plain)} == {"manual"}
    # Bookmarks and grouped notes survive real writing, including the final continuation.
    assert len(Document(paths["docx"]["docx"]).tables) == 3
    for k, file in paths["docx"].items():
        assert [p.text for p in Document(file).paragraphs] == [p.text for p in Document(plain["docx"][k]).paragraphs]
    for k, file in paths["html"].items():
        assert html.fromstring(file.read_bytes()).text_content() == html.fromstring(plain["html"][k].read_bytes()).text_content()
    for k, file in paths["markdown"].items():
        from markdown_it import MarkdownIt
        parser = MarkdownIt("commonmark", {"html": True}).enable("table")
        content = file.read_text()
        original = plain["markdown"][k].read_text()
        assert re.sub(r'<span data-dat-fact="DATF_[^"]+">|</span><!--DAT:E:DATF_[^>]+-->', "", content) == original
        assert html.fromstring(parser.render(content)).text_content() == html.fromstring(parser.render(original)).text_content()
    receipt = summarize({}, {}, output)
    assert recorded_review({"mock": False, "finding_review": receipt}) == receipt
    assert "统计全量" not in repr(receipt) and "100条" not in repr(receipt)


@pytest.mark.parametrize(("fmt", "when"), [
    ("docx", "field"), ("html", "field"), ("markdown", "field"),
    ("docx", "duplicate"), ("html", "missing-end"), ("markdown", "duplicate"),
])
def test_missing_wrong_and_repeated_actual_markers_do_not_read_other_copies(tmp_path, fmt, when):
    root, spec, data = fixture(tmp_path)
    plan = prepare_artifacts(load_profile(str(root)), spec, data)
    with publishing(plan.prose):
        paths = render_files(tmp_path, root, data)
    field = plan.prose[0].fields[0].anchor
    path = paths[fmt][fmt]
    if fmt == "html":
        tree = html.fromstring(path.read_bytes())
        element = tree.xpath(f'//span[@data-dat-fact="{field}"]')[0]
        if when == "field":
            element.text = "999条"
        else:
            end = element.getnext()
            end.getparent().remove(end)
        path.write_bytes(html.tostring(tree, encoding="utf-8"))
    elif fmt == "markdown":
        content = path.read_text()
        original = f'<span data-dat-fact="{field}">100条</span><!--DAT:E:{field}-->'
        assert original in content
        path.write_text(content.replace(original, original.replace("100条", "999条") if when == "field"
                                         else original + original, 1))
    else:
        from copy import deepcopy

        doc = Document(path)
        start = doc.element.body.xpath(f'.//w:bookmarkStart[@w:name="{field}"]')[0]
        if when == "field":
            node = start.getnext().find(qn("w:t"))
            assert node.text == "100条"
            node.text = "999条"
        else:
            start.addnext(deepcopy(start))
        doc.save(path)
    data["metric_results"]["full"]["total"] = 999
    bad = [x for x in checked(plan, paths) if x["status"] != "verified"]
    assert [(x["format"], x["table"], x["status"]) for x in bad] == [(fmt, "第 1 块 · 正文", "mismatch")], bad
    assert "第 1 个" in bad[0]["reason"] and "999" not in repr(bad)


def test_unrelated_markup_cannot_certify_old_file_or_replace_current_anchor(tmp_path):
    root, spec, data = fixture(tmp_path)
    plan = prepare_artifacts(load_profile(str(root)), spec, data)
    with publishing(plan.prose):
        paths = render_files(tmp_path / "current", root, data)
    old = render_files(tmp_path / "old", root, data)
    first = plan.prose[0].fields[0].anchor
    fake = "DATF_000000000000_1"
    for edition in (paths, old):
        file = edition["markdown"]["markdown"]
        text = file.read_text()
        file.write_text(text.replace(first, fake) +
            f'\n\n手写的相同词和数值 <span data-dat-fact="{fake}">100条</span><!--DAT:E:{fake}-->\n')
    broken = next(r for r in checked(plan, paths) if r["format"]=="markdown" and r["table"]=="第 1 块 · 正文")
    assert broken["status"] == "mismatch"
    assert all(r["status"] == "manual" for r in checked(plan, old))
