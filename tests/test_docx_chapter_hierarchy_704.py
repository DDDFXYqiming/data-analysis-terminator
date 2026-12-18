"""Word's native heading hierarchy belongs to the report, not its style or overview."""
import json
from xml.etree import ElementTree
from zipfile import ZipFile

from terminator.render.docx_report import render_all_docx


W = {"w": "http://schemas.openxmlformats.org/wordprocessingml/2006/main"}
CHAPTERS = (
    ("一、整体情况", "1.1 全网总量与月度趋势"),
    ("二、TOP问题深度分析", "2.1 问题总览"),
    ("三、问题画像与治理建议", "3.1 治理措施"),
    ("四、成果与建议", "4.1 下一步计划"),
)
KEEP = "人工撰写的章节概要只出现一次"


def _profile(path, *, overviews=None, preset=None):
    path.mkdir()
    body = {"lead": {"blocks": [{"type": "text", "text": "用户自己的摘要"}]}}
    chapters = [
        {"id": "cover", "number": 0, "title": "标题，不得变成大章",
         "sections": [{"id": "cover_title", "renderer": "report_header", "title": "报告封面"}]},
        {"id": "lead", "number": 0, "title": "摘要", "sections": [{"id": "lead", "title": "摘要", "renderer": "table_section"}]},
    ]
    for i, (chapter, section) in enumerate(CHAPTERS, 1):
        cid = f"c{i}"
        sid = f"s{i}"
        chapters.append({"id": cid, "number": i, "title": chapter.split("、", 1)[1],
                         "sections": [{"id": sid, "title": section.split(" ", 1)[1], "renderer": "table_section"}]})
        body[sid] = {"blocks": [{"type": "text", "text": f"用户写的正文 {i}"}]}
    chapters.append({"id": "no_visible_heading", "number": 5, "title": "",
                     "sections": [{"id": "no_heading_text", "title": "保留隐藏章的正文", "renderer": "table_section"}]})
    body["no_heading_text"] = {"blocks": [{"type": "text", "text": "没有大章标题也必须有正文"}]}
    docx = {"page": {"margin_cm": [1.7, 1.8, 1.9, 2.0]}}
    if preset:
        docx["preset"] = preset
    for part, value in {
        "data": {}, "metrics": {},
        "report": {"title": "虚构月报", "heading_titles": "plain-v2", "chapters": chapters,
                   "outputs": {"docx": [{"key": "full", "filename": "full.docx"},
                                        {"key": "single", "filename": "part.docx", "chapter": "c1"}]}},
        "render": {"docx": docx, "content_templates": {"sections": body, "chapter_overviews": overviews or {}}},
    }.items():
        (path / f"{part}.json").write_text(json.dumps(value), encoding="utf-8")


def _paragraphs(path):
    with ZipFile(path) as archive:
        root = ElementTree.fromstring(archive.read("word/document.xml"))
    result = []
    for node in root.findall("w:body/w:p", W):
        style = node.find("w:pPr/w:pStyle", W)
        text = "".join(n.text or "" for n in node.findall(".//w:t", W))
        if text:
            result.append((style.attrib.get(f"{{{W['w']}}}val") if style is not None else None, text))
    return result


def test_word_uses_numbered_chapters_without_overviews_and_keeps_opt_outs(tmp_path):
    profile = tmp_path / "own"
    _profile(profile)
    files = render_all_docx({}, {}, tmp_path / "out", str(profile))
    full = _paragraphs(files["full"])
    for chapter, section in CHAPTERS:
        assert ("Heading2", chapter) in full, full
        assert full[full.index(("Heading2", chapter)) + 1] == ("Heading3", section)
    assert full.count(("Heading2", "摘要")) == 1
    assert full.count(("Heading1", "虚构月报")) == 1
    assert not any(text in {"标题，不得变成大章", "五、"} for _, text in full)
    assert ("Heading2", "5.1 保留隐藏章的正文") in full
    assert (None, "没有大章标题也必须有正文") in full
    assert all((None, f"用户写的正文 {i}") in full for i in range(1, 5))
    assert ("Heading2", CHAPTERS[0][1]) in _paragraphs(files["single"])
    assert not any(text == CHAPTERS[0][0] for _, text in _paragraphs(files["single"]))


def test_word_retains_nonempty_author_overview_and_formal_preset(tmp_path):
    for preset in (None, "formal"):
        profile = tmp_path / (preset or "own")
        _profile(profile, overviews={"c1": KEEP}, preset=preset)
        files = render_all_docx({}, {}, tmp_path / (preset or "out"), str(profile))
        full = _paragraphs(files["full"])
        i = full.index(("Heading2", CHAPTERS[0][0]))
        assert full[i + 1][1] == KEEP
        assert full[i + 2] == ("Heading3", CHAPTERS[0][1])
        assert sum(text == KEEP for _, text in full) == 1
        assert ("Heading2", CHAPTERS[1][0]) in full
        if preset == "formal":
            assert ("Heading1", CHAPTERS[0][0]) in _paragraphs(files["single"])
