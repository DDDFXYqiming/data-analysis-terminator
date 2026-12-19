"""Inspect presentation values in an uploaded Word document, without importing the document."""

from __future__ import annotations

import re
import zlib
from contextlib import contextmanager
from io import BytesIO
from typing import Literal
from zipfile import BadZipFile, ZipFile

from fastapi import APIRouter, File, HTTPException, UploadFile
from lxml import etree
from pydantic import BaseModel

UPLOAD_LIMIT = 16 * 1024 * 1024
XML_LIMIT = 6 * 1024 * 1024
W = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
R = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
NS = {"w": W, "r": R}
FOOTER = re.compile(r"^(?:/word/)?(footer[0-9]*\.xml)$")
FONT_NAME = re.compile(r"[^\x00-\x1f\x7f<>;{}]{1,100}")


class FontPatch(BaseModel):
    asiatype: str | None = None
    latin: str | None = None
    size: float | None = None
    bold: bool | None = None
    align: Literal["left", "center", "right", "justify"] | None = None
    space_before_pt: float | None = None
    space_after_pt: float | None = None
    first_line_chars: float | None = None
    line_spacing: float | None = None
    line_spacing_pt: float | None = None


class PagePatch(BaseModel):
    size: Literal["A4", "A3"] | None = None
    margin_cm: list[float] | None = None


class TablePatch(BaseModel):
    repeat_header_row: bool


class FooterPatch(BaseModel):
    page_number: bool


class WordStylePreview(BaseModel):
    page: PagePatch | None = None
    body: FontPatch | None = None
    headings: dict[int, FontPatch]
    table: TablePatch | None = None
    footer: FooterPatch | None = None
    warnings: list[str]


def _xml(archive: ZipFile, path: str, *, required: bool = False, limit: int = XML_LIMIT):
    try:
        member = archive.getinfo(path)
    except KeyError:
        if not required:
            return None
        raise ValueError("缺少 Word 的文档或样式结构") from None
    if member.file_size > limit or member.flag_bits & 1:
        raise ValueError("Word 的版式部件太大或已加密，无法预览")
    with archive.open(member) as stream:
        data = stream.read(limit + 1)
    if len(data) > limit:
        raise ValueError("Word 的版式部件太大，无法预览")
    try:
        parser = etree.XMLParser(resolve_entities=False, load_dtd=False, no_network=True)
        root = etree.fromstring(data, parser)
        if root.getroottree().docinfo.doctype:
            raise ValueError("无法读取包含自定义 DTD 的 Word 文件")
        return root
    except etree.XMLSyntaxError:
        raise ValueError("Word 的版式 XML 损坏") from None


def _get(elem, path: str, attr: str = "val"):
    row = elem.find(path, namespaces=NS) if elem is not None else None
    return row.get(f"{{{W}}}{attr}") if row is not None else None


def _measure(raw, divisor: float, low: float, high: float):
    if raw is None or not re.fullmatch(r"[0-9]{1,7}", raw):
        return None
    value = int(raw) / divisor
    return round(value, 2) if low <= value <= high else None


def _font(raw):
    value = (raw or "").strip()
    return value if FONT_NAME.fullmatch(value) else None


def _run_props(elem):
    body = {
        "asiatype": _font(_get(elem, "w:rFonts", "eastAsia")),
        "latin": _font(_get(elem, "w:rFonts", "ascii") or _get(elem, "w:rFonts", "hAnsi")),
        "size": _measure(_get(elem, "w:sz"), 2, 6, 72),
    }
    if elem is not None and elem.find("w:b", namespaces=NS) is not None:
        body["bold"] = (_get(elem, "w:b") or "1").lower() not in {"0", "false", "off"}
    return {k: v for k, v in body.items() if v is not None}


def _para_props(elem):
    result = {}
    for key, attr in (("space_before_pt", "before"), ("space_after_pt", "after")):
        size = _measure(_get(elem, "w:spacing", attr), 20, 0, 100)
        if size is not None:
            result[key] = size
    align = _get(elem, "w:jc")
    align = {"both": "justify", "start": "left", "end": "right"}.get(align, align)
    if align in {"left", "center", "right", "justify"}:
        result["align"] = align
    first = _measure(_get(elem, "w:ind", "firstLineChars"), 100, 0, 8)
    first_twips = _measure(_get(elem, "w:ind", "firstLine"), 1, 0, 11520)
    if first is not None:
        result["first_line_chars"] = first
        result["_first_line_twips"] = None
    elif first_twips is not None:
        result["first_line_chars"] = None
        result["_first_line_twips"] = first_twips
    elif _get(elem, "w:ind", "hanging") or _get(elem, "w:ind", "hangingChars"):
        result["first_line_chars"] = None
        result["_first_line_twips"] = None
    line = _get(elem, "w:spacing", "line")
    rule = _get(elem, "w:spacing", "lineRule") or "auto"
    if line is not None:
        if rule == "exact":
            result["line_spacing_pt"] = _measure(line, 20, 8, 120)
            result["line_spacing"] = None
        elif rule == "auto":
            result["line_spacing"] = _measure(line, 240, 0.5, 5)
            result["line_spacing_pt"] = 0 if result["line_spacing"] is not None else None
        else:
            # "At least" is not the same as exact spacing; leave the destination untouched.
            result["line_spacing"] = result["line_spacing_pt"] = None
    return result


def _consensus(samples):
    if not samples:
        return {}, False
    keys = set().union(*(item.keys() for item in samples))
    shared = {key: samples[0][key] for key in keys
              if key in samples[0] and all(key in row and row[key] == samples[0][key] for row in samples)}
    return shared, len(shared) != len(keys)


def _uniform(samples):
    return _consensus(samples)[0]


def _finish(props):
    props = dict(props)
    twips = props.pop("_first_line_twips", None)
    if twips is not None and props.get("size"):
        chars = round(twips / (20 * props["size"]), 2)
        if chars <= 8:
            props["first_line_chars"] = chars
    return {k: v for k, v in props.items() if v is not None}


def _style_groups(styles, document, warnings: list[str]):
    defaults = styles.find("w:docDefaults", namespaces=NS)
    baseline = {}
    if defaults is not None:
        baseline.update(_run_props(defaults.find("w:rPrDefault/w:rPr", namespaces=NS)))
        baseline.update(_para_props(defaults.find("w:pPrDefault/w:pPr", namespaces=NS)))
    paragraphs = {s.get(f"{{{W}}}styleId"): s for s in styles.findall("w:style", namespaces=NS)
                  if s.get(f"{{{W}}}type") == "paragraph" and s.get(f"{{{W}}}styleId")}
    default_id = next((key for key, row in paragraphs.items() if row.get(f"{{{W}}}default") == "1"), "Normal")

    def lineage(style):
        visited = set()
        while style in paragraphs and style not in visited and len(visited) < 24:
            visited.add(style)
            row = paragraphs[style]
            yield row
            style = _get(row, "w:basedOn")

    def group(style):
        for row in lineage(style):
            name = (_get(row, "w:name") or row.get(f"{{{W}}}styleId") or "").lower().replace(" ", "")
            if name in {"title", "标题"}:
                return "title"
            if name in {"caption", "题注"}:
                # Caption often inherits Normal but is not a body-font sample.
                return None
            if name in {"normal", "bodytext", "正文", "普通"}:
                return "body"
            match = re.fullmatch(r"(?:heading|标题)([1-4])", name)
            if match:
                return int(match.group(1))
            outline = _get(row, "w:pPr/w:outlineLvl")
            if outline in {"0", "1", "2", "3"}:
                return int(outline) + 1
        return None

    def values(style, p=None):
        out = dict(baseline)
        for row in reversed(list(lineage(style))):
            out.update(_run_props(row.find("w:rPr", namespaces=NS)))
            out.update(_para_props(row.find("w:pPr", namespaces=NS)))
        if p is not None:
            out.update(_para_props(p.find("w:pPr", namespaces=NS)))
            runs = [_run_props(r.find("w:rPr", namespaces=NS)) for r in p.findall("w:r", namespaces=NS)
                    if r.find("w:t", namespaces=NS) is not None]
            out.update(_uniform(runs))
        return _finish(out)

    seen = {}
    # The XML has already been bounded; sampling caps work in long manuscripts and avoids
    # treating isolated manual emphasis as a reusable style.
    for paragraph in document.findall("w:body/w:p", namespaces=NS)[:10000]:
        if next(paragraph.iter(f"{{{W}}}t"), None) is None:
            continue
        style = _get(paragraph, "w:pPr/w:pStyle") or default_id
        category = group(style)
        if category is not None and len(seen.get(category, [])) < 40:
            seen.setdefault(category, []).append(values(style, paragraph))
    if "body" not in seen and default_id in paragraphs:
        seen["body"] = [values(default_id)]
        warnings.append("未识别正文段落；只读取参考文件的默认段落样式")
    offset = int("title" in seen)
    mappings = {"title": 1, **{level: level + offset for level in range(1, 5 - offset)}}
    out, headings = None, {}
    for category, samples in seen.items():
        patch, mixed = _consensus(samples)
        if mixed:
            warnings.append(("正文" if category == "body" else "同级标题") + "存在不同样式，只导入共同设置")
        if category == "body":
            patch.pop("bold", None)
            patch.pop("align", None)
            out = patch or None
        elif category in mappings:
            # The renderer keeps heading numbering and indentation behavior on the target.
            for key in ("line_spacing", "line_spacing_pt", "first_line_chars"):
                patch.pop(key, None)
            if patch:
                headings[mappings[category]] = patch
    return out, headings


def _page(sections, warnings: list[str]):
    sizes, margins = [], []
    for section in sections:
        width = _measure(_get(section, "w:pgSz", "w"), 1, 1000, 50000)
        height = _measure(_get(section, "w:pgSz", "h"), 1, 1000, 50000)
        size = next((name for name, pair in {"A4": (11906, 16838), "A3": (16838, 23811)}.items()
                     if width and height and abs(width - pair[0]) <= 25 and abs(height - pair[1]) <= 25), None)
        sizes.append(size)
        margin = [_measure(_get(section, "w:pgMar", edge), 1440 / 2.54, 0, 10)
                  for edge in ("top", "bottom", "left", "right")]
        if all(x is not None for x in margin) and margin[0] + margin[1] < 27 and margin[2] + margin[3] < 19:
            margins.append(margin)
        else:
            margins.append(None)
    unique_size = sizes[0] if sizes and all(x == sizes[0] for x in sizes) else None
    unique_margins = margins[0] if margins and all(x == margins[0] for x in margins) else None
    if not unique_size:
        warnings.append("纸张不一致、为横向或不是已支持的 A4/A3；保留当前方案纸张")
    if not unique_margins:
        warnings.append("各节页边距不一致或不可读取；保留当前方案页边距")
    return {"size": unique_size, "margin_cm": unique_margins} if unique_size or unique_margins else None


def _footer(archive, sections, warnings):
    refs = [x for section in sections for x in section.findall("w:footerReference", namespaces=NS)]
    if not refs:
        return False if sections else None
    relations = _xml(archive, "word/_rels/document.xml.rels", limit=256 * 1024)
    if relations is None:
        warnings.append("未能识别参考页脚；保留当前页码设置")
        return None
    targets = {r.get("Id"): FOOTER.fullmatch(r.get("Target") or "") for r in relations
               if (r.get("Type") or "").endswith("/footer") and r.get("TargetMode") != "External"}
    outcomes = []
    ids = set(ref.get(f"{{{R}}}id") for ref in refs)
    if len(ids) > 20:
        warnings.append("参考文件页脚变化较多；保留当前页码设置")
        return None
    for rid in ids:
        name = targets.get(rid)
        footer = _xml(archive, "word/" + name[1], limit=512 * 1024) if name else None
        if footer is None:
            warnings.append("未能识别参考页脚；保留当前页码设置")
            return None
        codes = [el.text or "" for el in footer.iter(f"{{{W}}}instrText")]
        codes.extend(el.get(f"{{{W}}}instr") or "" for el in footer.iter(f"{{{W}}}fldSimple"))
        outcomes.append(any(re.match(r"^\s*PAGE(?:\s|$)", code, re.I) for code in codes))
    if outcomes and all(x == outcomes[0] for x in outcomes):
        return outcomes[0]
    warnings.append("不同页脚的页码设置不一致；保留当前页码设置")
    return None


@contextmanager
def read_word_package(raw: bytes):
    if not raw or len(raw) > UPLOAD_LIMIT:
        raise ValueError("请选择不超过 16 MiB 的 .docx 文件")
    try:
        with ZipFile(BytesIO(raw)) as archive:
            names = archive.namelist()
            if len(names) > 3000 or len(set(names)) != len(names):
                raise ValueError("Word 文件结构包含过多或重名部件")
            document = _xml(archive, "word/document.xml", required=True)
            styles = _xml(archive, "word/styles.xml", required=True)
            if document.tag != f"{{{W}}}document" or styles.tag != f"{{{W}}}styles":
                raise ValueError("不支持此 Word 文件的版式结构")
            yield archive, document, styles
    except (BadZipFile, RuntimeError, NotImplementedError, OSError, zlib.error):
        raise ValueError("文件不是可读取的 .docx，或文档已损坏") from None


def word_style_from_parts(archive, document, styles, *, require_values=False) -> WordStylePreview:
    warnings: list[str] = []
    sections = document.findall("w:body/w:p/w:pPr/w:sectPr", namespaces=NS)
    sections.extend(document.findall("w:body/w:sectPr", namespaces=NS))
    page = _page(sections, warnings)
    body, headings = _style_groups(styles, document, warnings)
    # Only contiguous header rows are effective in Word. Import the presence of
    # repeated headers, not the source's table structure.
    top_rows = document.findall("w:body/w:tbl/w:tr[1]", namespaces=NS)
    repeats = [row.find("w:trPr/w:tblHeader", namespaces=NS) is not None and
               (_get(row, "w:trPr/w:tblHeader") or "1") not in {"0", "false", "off"} for row in top_rows]
    table = {"repeat_header_row": repeats[0]} if repeats and all(x == repeats[0] for x in repeats) else None
    if repeats and not table:
        warnings.append("参考表的重复表头设置不一致；保留当前表格设置")
    footer = _footer(archive, sections, warnings)
    if require_values and not any((page, body, headings, table, footer is not None)):
        raise ValueError("没有可用于当前方案的明确版式")
    if not (body or {}).get("asiatype"):
        warnings.append("没有明确的正文中文字体；主题字体不推断，保留方案字体")
    warnings.extend([
        "只复用版式字段，不导入正文、图片、页眉页脚文字、现有目录或自定义编号",
        "局部排版、未支持的样式和文档级编号保留当前方案；字体是否已安装需在打开成品的电脑核对",
    ])
    return WordStylePreview(page=page, body=body, headings=headings, table=table,
                            footer={"page_number": footer} if footer is not None else None,
                            warnings=list(dict.fromkeys(warnings)))


def inspect_word_style(raw: bytes) -> WordStylePreview:
    with read_word_package(raw) as (archive, document, styles):
        return word_style_from_parts(archive, document, styles, require_values=True)


router = APIRouter()


@router.post("/api/word-style/preview", response_model=WordStylePreview, response_model_exclude_none=True)
def preview_word_style(file: UploadFile = File(...)) -> WordStylePreview:
    if not (file.filename or "").lower().endswith(".docx"):
        raise HTTPException(400, "请选择 .docx 参考文件")
    try:
        return inspect_word_style(file.file.read(UPLOAD_LIMIT + 1))
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from None
