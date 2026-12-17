from io import BytesIO

from docx import Document
from PIL import Image

from terminator.render.blocks import Figure, markdown_to_blocks
from terminator.render.md_to_html import _md_to_html
from terminator.render.raster_evidence import image_markdown, parse_image
from terminator.report_reading import read_report, safe_picture


def picture():
    file=BytesIO()
    Image.new("RGB",(120,80),"teal").save(file,format="PNG")
    return file.getvalue()


def test_historical_raster_cannot_reference_files_active_svg_or_external_resources():
    assert not safe_picture(b"not a raster")
    for value in ("https://example.invalid/x.png","file:///tmp/x.png","data:image/svg+xml;base64,PHN2Zy8+",
                  "data:image/jpeg;base64,SGVsbG8="):
        assert not image_markdown(value,"来源")
        text=f"![历史静态原图：来源]({value})"
        assert not parse_image(text)
        assert not any(isinstance(b,Figure) for b in markdown_to_blocks(text))
        assert "<img" not in _md_to_html(text)
    url=safe_picture(picture())
    line=image_markdown(url,"原图")
    assert parse_image(line)[1]==url
    assert isinstance(markdown_to_blocks(line)[0],Figure)
    assert '<img src="data:image/jpeg;base64,' in _md_to_html(line)


def test_local_text_emphasis_table_note_and_raw_document_remain_distinct():
    doc=Document()
    p=doc.add_paragraph("先保留")
    p.add_run("醒目标记").bold=True
    doc.add_paragraph("表注：人工核对",style="Caption")
    doc.add_picture(BytesIO(picture()))
    stream=BytesIO();doc.save(stream)
    src=stream.getvalue()
    body, note, image=read_report("review.docx",src)
    assert (body["original"],body["emphasis"])==("先保留醒目标记",["醒目标记"])
    assert note["kind"]=="表注"
    assert bool(image["image"])
    assert stream.getvalue()==src
