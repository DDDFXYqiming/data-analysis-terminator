import io
import json
import re
import shutil
import subprocess
from zipfile import ZipFile

from docx import Document
from docx.oxml import OxmlElement
from docx.shared import Cm, Pt
from fastapi.testclient import TestClient
from PIL import Image
import pytest

from terminator.api.app import app
from terminator.api.word_compare import compare_word_documents


def make_word(*, delivery=False, path=None):
    document = Document()
    section = document.sections[0]
    section.page_width, section.page_height = Cm(21), Cm(29.7)
    section.left_margin = Cm(2 if delivery else 3)
    document.styles["Normal"].font.size = Pt(16 if delivery else 14)
    document.styles["Normal"].paragraph_format.line_spacing = Pt(28 if delivery else 23)
    document.add_heading("总报告", 0)
    document.add_paragraph("原始正文隐私标记，不进入核对响应")
    document.add_heading("一、质量基线", 1)
    document.add_heading("1.1 处置长表", 2)
    document.add_paragraph("表1-1 本期明细", style="Caption")
    pic = io.BytesIO()
    Image.new("RGB", (24, 20), (40, 200, 150)).save(pic, "PNG")
    pic.seek(0)
    if delivery:
        document.add_picture(pic, width=Cm(2))
        document.add_paragraph("图1-1 工作轨迹", style="Caption")
        document.add_paragraph("表1-1 本期明细", style="Caption")
    table = document.add_table(rows=(17 if delivery else 31) + 1, cols=2)
    table.rows[0]._tr.get_or_add_trPr().append(OxmlElement("w:tblHeader"))
    table.cell(0, 0).text = "纵向行标记"
    table.cell(0, 1).text = "成品字段" if delivery else "参考字段"
    for i, row in enumerate(table.rows[1:], 1):
        row.cells[0].text = f"ROW{i:02}"
        row.cells[1].text = "明细值秘标 " + "中文复核与材料交接。" * 11
    if not delivery:
        document.add_picture(pic, width=Cm(2))
        document.add_paragraph("图1-1 工作轨迹", style="Caption")
    document.add_heading("二、仅成品" if delivery else "二、仅参考稿", 1)
    document.add_paragraph("无外部动作")
    stream = io.BytesIO()
    document.save(stream)
    if path:
        path.write_bytes(stream.getvalue())
    return stream.getvalue()


def query(reference, delivery, names=("old.docx", "final.docx")):
    return TestClient(app).post("/api/word-style/compare", files={
        "reference": (names[0], reference), "delivery": (names[1], delivery),
    })


def test_compares_observable_content_and_does_not_echo_body_or_table_data():
    response = query(make_word(), make_word(delivery=True))
    assert response.is_success, response.text
    result = response.json()
    assert "原始正文隐私标记" not in response.text and "明细值秘标" not in response.text
    assert result["referenceTotals"] == {"sections": 3, "tables": 1, "visuals": 1, "nested": 0}
    assert result["deliveryTotals"] == result["referenceTotals"]
    side = next(r for r in result["sections"] if r.get("reference", {}).get("path", [])[-1:] == ["1.1 处置长表"])
    assert side["state"] == "matched"
    assert [obj["kind"] for obj in side["reference"]["objects"]] == ["table", "visual"]
    assert [obj["kind"] for obj in side["delivery"]["objects"]] == ["visual", "table"]
    assert side["reference"]["objects"][0] == {
        "kind": "table", "caption": "表1-1 本期明细", "xmlRows": 32, "repeatRows": 1,
        "repeatedLabels": ["纵向行标记", "参考字段"],
    }
    assert side["delivery"]["objects"][1]["xmlRows"] == 18
    assert any("行数" in item for item in side["findings"])
    assert any("表头内容" in item for item in side["findings"])
    assert any("图表类型顺序" in item for item in side["findings"])
    assert {r["state"] for r in result["sections"]} >= {"reference_only", "delivery_only"}
    assert any(r["state"] == "different" and r["label"] == "正文 · 字号（磅）"
               and (r["reference"], r["delivery"]) == ("14.0", "16.0") for r in result["layout"])
    assert any(r["state"] == "different" and "页边距" in r["label"] for r in result["layout"])
    assert "最终分页" in " ".join(result["warnings"])
    assert not {"pageCount", "pageNumber"} & result.keys()


def test_failed_uploads_report_which_file_without_side_effects():
    reference = make_word()
    bad = query(reference, b"not a document")
    assert bad.status_code == 400 and bad.json()["detail"].startswith("成品：")
    bad_ext = query(reference, reference, names=("bad.odt", "good.docx"))
    assert bad_ext.status_code == 400 and bad_ext.json()["detail"].startswith("参考稿：")
    unsupported = io.BytesIO()
    with ZipFile(unsupported, "w") as z:
        z.writestr("word/document.xml", b"<notdoc />")
    assert query(unsupported.getvalue(), reference).status_code == 400


def test_native_table_name_can_pair_without_guessing_an_adjacent_paragraph():
    from docx.oxml.ns import qn

    def named(rows, with_name):
        doc = Document()
        doc.add_heading("业务范围", 1)
        doc.add_paragraph("不可把这个普通段落猜成题注")
        tbl = doc.add_table(rows=rows, cols=1)
        if with_name:
            label = OxmlElement("w:tblCaption")
            label.set(qn("w:val"), "延续明细")
            tbl._tbl.tblPr.append(label)
        output = io.BytesIO()
        doc.save(output)
        return output.getvalue()

    diff = compare_word_documents(named(3, True), named(4, True)).sections[0]
    assert diff.reference.objects[0].caption == "延续明细"
    assert any("原生行数" in item for item in diff.findings)
    old = compare_word_documents(named(3, False), named(4, True)).sections[0]
    assert old.reference.objects[0].caption is None
    assert any("未自动认作" in item for item in old.findings)


def test_repeated_titles_are_not_guess_matched():
    def duplicate(parent):
        document = Document()
        document.add_heading(parent, 1)
        document.add_heading("重复标题", 2)
        document.add_heading("重复标题", 2)
        out = io.BytesIO()
        document.save(out)
        return out.getvalue()

    diff = compare_word_documents(duplicate("旧父章节"), duplicate("新父章节"))
    repeated = [i for i in diff.sections if (i.reference or i.delivery).path[-1:] == ["重复标题"]]
    assert len(repeated) == 4 and all(x.state == "ambiguous" for x in repeated)


def render_pdf_report(source, folder):
    soffice, pdftotext = shutil.which("soffice"), shutil.which("pdftotext")
    if not soffice or not pdftotext:
        pytest.skip("Independent DOCX pagination check requires LibreOffice and Poppler")
    options = [soffice, "-env:UserInstallation=" + (folder / "lo").as_uri(),
               "--headless", "--convert-to", "pdf", "--outdir", str(folder), str(source)]
    subprocess.run(options, capture_output=True, timeout=45, check=True)
    pdf = folder / (source.stem + ".pdf")
    text = subprocess.run([pdftotext, "-layout", str(pdf), "-"], capture_output=True, text=True, check=True).stdout
    return [p for p in text.split("\f") if p.strip()]


def test_snapshot_comparison_does_not_treat_physical_page_count_as_native_row_count(tmp_path):
    a = tmp_path / "ref.docx"
    b = tmp_path / "delivery.docx"
    ma = make_word(path=a)
    mb = make_word(delivery=True, path=b)
    ap = render_pdf_report(a, tmp_path)
    bp = render_pdf_report(b, tmp_path)
    for pages, count in [(ap, 31), (bp, 17)]:
        body = "".join(pages)
        assert len(pages) > 1
        for i in range(1, count + 1):
            assert len(re.findall(fr"\bROW{i:02}\b", body)) == 1
    assert len(ap) != len(bp)
    diff = compare_word_documents(ma, mb).model_dump()
    assert len(ap) != diff["referenceTotals"]["tables"]
    assert len(bp) != diff["deliveryTotals"]["tables"]
    assert "最终分页" in json.dumps(diff["warnings"], ensure_ascii=False)
