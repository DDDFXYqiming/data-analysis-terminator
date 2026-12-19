from pathlib import Path

import pytest
import yaml
from docx import Document
from lxml import html

from terminator.config import load_profile, load_report_spec
from terminator.render.artifact_readback import prepare_artifacts, read_artifacts
from terminator.render.docx_report import render_all_docx
from terminator.render.html_report import render_all_html
from terminator.render.markdown import render_all_markdown
from terminator.report_findings import recorded_review, summarize


def profile_files(root: Path, *, layout="report", formal=False, source=None, extra_chapter=False):
    outputs = {
        fmt: [{"key": fmt, "filename": f"full.{ext}"},
              {"key": f"{fmt}_ch", "chapter": "overview", "filename": f"chapter.{ext}"}]
        for fmt, ext in (("markdown", "md"), ("html", "html"), ("docx", "docx"))
    }
    if source is None:
        source = ("累计 {full.total}条，头部 {rank::items.0.pct:pct}%。\n\n"
                  "本期零值 {full.zero:pct}%，本期空 {full.empty}%，人工口径70%。")
    chapters = [{"id": "overview", "title": "总体核对", "number": 1, "sections": [
        {"id": "ordinary", "title": "名次核对", "renderer": "table_section", "metrics": []}]}]
    if extra_chapter:
        chapters.append({"id": "duplicate", "title": "总体核对", "number": 1, "sections": []})
    render = {"markdown": {"layout": layout}, "docx": {"preset": "formal" if formal else "standard"},
              "content_templates": {"chapter_overviews": {"overview": source}, "sections": {"ordinary": {
                  "blocks": [{"type": "text", "text": "这个段落重复写累计 100条，头部 40.00%。"}]}}}}
    report = {"title": "合成专题交付", "chapters": chapters, "outputs": outputs}
    metric_results = {"full": {"total": 100, "zero": 0, "empty": None}, "rank": {"items": [{"pct": 40}]}}
    data = {"metric_results": metric_results, "raw": {"overview": metric_results},
            "date_range": ("2026-01-01", "2026-03-31")}
    root.mkdir()
    for kind, part in (("data", {"adapter": "raw"}), ("report", report), ("render", render), ("metrics", {"metrics": []})):
        (root / f"{kind}.yaml").write_text(yaml.safe_dump(part, allow_unicode=True, sort_keys=False), encoding="utf-8")
    return load_profile(str(root)), load_report_spec(str(root)), data


def render_files(tmp_path, root, data):
    return {
        "markdown": render_all_markdown(data, {}, tmp_path / "md", str(root)),
        "html": render_all_html(data, {}, tmp_path / "html", str(root)),
        "docx": render_all_docx(data, {}, tmp_path / "word", str(root)),
    }


@pytest.mark.parametrize("layout,formal", [("report", False), ("brief", True), ("archive", True)])
def test_actual_full_and_chapter_exports_read_bound_fields_not_rhetoric(tmp_path, layout, formal):
    root = tmp_path / "profile"
    profile, spec, report = profile_files(root, layout=layout, formal=formal)
    plan = prepare_artifacts(profile, spec, report)
    paths = render_files(tmp_path, root, report)
    checks = read_artifacts(plan, paths)
    assert len(checks) == 12 and {row["status"] for row in checks} == {"verified"}, checks
    assert {row["format"] for row in checks} == {"markdown", "html", "docx"}
    assert all(row["kind"] == "overview" and row["rows"] == 2 for row in checks)
    assert {row["table"] for row in checks} == {"章节概要 · 第 1 段", "章节概要 · 第 2 段"}
    receipt = summarize({}, {}, checks)
    assert recorded_review({"mock": False, "finding_review": receipt}) == receipt
    assert all(phrase not in repr(receipt) for phrase in ("100条", "40.00%", "人工口径", "本期空"))


def test_readback_does_not_pass_when_only_the_word_overview_number_is_changed(tmp_path):
    root = tmp_path / "profile"
    profile, spec, report = profile_files(root)
    plan = prepare_artifacts(profile, spec, report)
    paths = render_files(tmp_path, root, report)
    report["metric_results"]["full"]["total"] = 999  # Does not rewrite the frozen comparison.
    path = paths["docx"]["docx"]
    doc = Document(path)
    paragraph = next(p for p in doc.paragraphs if p.text.startswith("累计 100条"))
    paragraph.text = paragraph.text.replace("100条", "120条")
    doc.save(path)
    checks = read_artifacts(plan, paths)
    issues = [row for row in checks if row["status"] != "verified"]
    assert [(row["format"], row["file"], row["table"], row["status"]) for row in issues] == [
        ("docx", "full.docx", "章节概要 · 第 1 段", "mismatch")]
    assert "第 1 个" in issues[0]["reason"] and "120" not in repr(issues)
    assert "累计 100" in str([p.text for p in Document(path).paragraphs if "这个段落" in p.text])


def test_removed_html_overview_and_ambiguous_heading_do_not_search_other_text(tmp_path):
    root = tmp_path / "profile"
    profile, spec, report = profile_files(root)
    plan = prepare_artifacts(profile, spec, report)
    paths = render_files(tmp_path, root, report)
    path = paths["html"]["html"]
    tree = html.fromstring(path.read_bytes())
    node = tree.xpath("//section[contains(@class, 'chapter-overview')]")[0]
    for paragraph in node.xpath("./p"):
        paragraph.drop_tree()
    path.write_bytes(html.tostring(tree, encoding="utf-8"))
    md = paths["markdown"]["markdown"]
    contents = md.read_text(encoding="utf-8")
    header = next(line for line in contents.splitlines() if line.startswith("## ") and "总体核对" in line)
    md.write_text(contents + "\n" + header + "\n\n累计 100条，头部 40.00%。", encoding="utf-8")
    checks = [r for r in read_artifacts(plan, paths) if r["status"] != "verified"]
    assert [(r["format"], r["status"]) for r in checks] == [("markdown", "manual"), ("html", "mismatch")]


def test_unknown_value_stays_unverified_but_other_paragraphs_still_check(tmp_path):
    root = tmp_path / "profile"
    source = "值 {full.missing}条；另值 {full.total}条。\n\n零值 {full.zero} 条。"
    profile, spec, report = profile_files(root, source=source)
    checks = read_artifacts(prepare_artifacts(profile, spec, report), render_files(tmp_path, root, report))
    assert len(checks) == 12
    assert {r["status"] for r in checks if r["table"].endswith("1 段")} == {"manual"}
    assert {r["status"] for r in checks if r["table"].endswith("2 段")} == {"verified"}


@pytest.mark.parametrize("source", ["累计 **{full.total}**", "{full.total}{full.zero}", "> {full.total}"])
def test_unsupported_markup_or_adjacent_fields_is_a_binding_manual(tmp_path, source):
    root = tmp_path / "profile"
    profile, spec, report = profile_files(root, source=source)
    result = read_artifacts(prepare_artifacts(profile, spec, report), {})
    assert [(row["format"], row["status"]) for row in result] == [("binding", "manual")]


def test_altered_unbound_anchor_does_not_certify_later_same_values(tmp_path):
    root = tmp_path / "profile"
    source = "原始说明。\n\n累计 {full.total}条。"
    profile, spec, report = profile_files(root, source=source)
    plan = prepare_artifacts(profile, spec, report)
    paths = render_files(tmp_path, root, report)
    md = paths["markdown"]["markdown"]
    md.write_text(md.read_text(encoding="utf-8").replace("原始说明。", "其他说明。"), encoding="utf-8")
    checks = [r for r in read_artifacts(plan, paths) if r["status"] != "verified"]
    assert [(r["file"], r["status"]) for r in checks] == [("full.md", "manual")]
