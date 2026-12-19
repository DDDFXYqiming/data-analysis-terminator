from io import BytesIO

from docx import Document
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Cm, Pt
from fastapi import FastAPI
from fastapi.testclient import TestClient

from terminator.api.word_style import inspect_word_style, router
from terminator.render.docx_style import DocxConfig, build_document


def reference_doc(*, mixed=False):
    doc = Document()
    section = doc.sections[0]
    section.page_width, section.page_height = Cm(21), Cm(29.7)
    for name, value in (("top", 2.2), ("bottom", 2.4), ("left", 2.6), ("right", 2.8)):
        setattr(section, name + "_margin", Cm(value))
    normal = doc.styles["Normal"]
    normal.font.name = "Times New Roman"
    normal.font.size = Pt(16)
    normal.paragraph_format.line_spacing = Pt(28)
    normal.paragraph_format.first_line_indent = Pt(32)
    normal.paragraph_format.space_before = Pt(3)
    normal.paragraph_format.space_after = Pt(7)
    normal.element.get_or_add_rPr().rFonts.set(qn("w:eastAsia"), "仿宋")
    for name, size, after, east in (("Title", 22, 9, "小标宋"), ("Heading 1", 18, 4, "黑体"),
                                    ("Heading 2", 15, 2, "楷体")):
        style = doc.styles[name]
        style.font.name = "Arial"
        style.font.size = Pt(size)
        style.element.get_or_add_rPr().rFonts.set(qn("w:eastAsia"), east)
        style.paragraph_format.space_after = Pt(after)
        doc.add_paragraph("SYNTH_REFERENCE_SOURCE_TEXT_ONLY", style=style)
    for i in range(2):
        p = doc.add_paragraph("REFERENCE_BODY_NOT_IMPORTED")
        if mixed and i == 1:
            p.runs[0].font.size = Pt(19)
    table = doc.add_table(rows=2, cols=2)
    tr_pr = table.rows[0]._tr.get_or_add_trPr()
    tr_pr.append(OxmlElement("w:tblHeader"))
    page = OxmlElement("w:fldSimple")
    page.set(qn("w:instr"), " PAGE ")
    section.footer.paragraphs[0]._p.append(page)
    raw = BytesIO()
    doc.save(raw)
    return raw.getvalue()


def test_reference_styles_and_layout_are_structured_without_source_text():
    patch = inspect_word_style(reference_doc()).model_dump(exclude_none=True)
    assert patch["page"] == {"size": "A4", "margin_cm": [2.2, 2.4, 2.6, 2.8]}
    assert patch["body"] == {"asiatype": "仿宋", "latin": "Times New Roman", "size": 16,
                             "line_spacing_pt": 28, "first_line_chars": 2, "space_before_pt": 3, "space_after_pt": 7}
    assert [(n, patch["headings"][n]["size"], patch["headings"][n]["asiatype"]) for n in (1, 2, 3)] == [
        (1, 22, "小标宋"), (2, 18, "黑体"), (3, 15, "楷体"),
    ]
    assert patch["table"] == {"repeat_header_row": True}
    assert patch["footer"] == {"page_number": True}
    assert "REFERENCE" not in str(patch)
    cfg = DocxConfig.from_profile({"render": {"docx": {
        "page": patch["page"], "fonts": {"body": patch["body"], "levels": list(patch["headings"].values())},
        "footer": patch["footer"], "table": patch["table"],
    }}})
    result = build_document(cfg)
    para = result.styles["Normal"].paragraph_format
    assert (para.line_spacing.pt, para.space_before.pt, para.space_after.pt) == (28, 3, 7)
    assert result.styles["Heading 1"].font.size.pt == 22


def test_reference_with_mixed_body_does_not_pick_an_arbitrary_font_size():
    patch = inspect_word_style(reference_doc(mixed=True))
    assert patch.body.size is None and patch.body.line_spacing_pt == 28
    assert any("不同样式" in note for note in patch.warnings)


def test_reference_preview_api_does_not_publish_source_text_and_rejects_invalid_files():
    app = FastAPI()
    app.include_router(router)
    with TestClient(app) as api:
        path = "/api/word-style/preview"
        assert api.post(path, files={"file": ("ref.doc", b"legacy")}).status_code == 400
        assert api.post(path, files={"file": ("ref.docx", b"not a document")}).status_code == 400
        preview = api.post(path, files={"file": ("sample.docx", reference_doc())})
        assert preview.status_code == 200, preview.text
        assert preview.json()["headings"]["2"]["size"] == 18
        assert "REFERENCE" not in preview.text
