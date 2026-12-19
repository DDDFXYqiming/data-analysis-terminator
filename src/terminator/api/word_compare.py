"""Compare observable DOCX structure without interpreting prose or guessing pagination."""
from __future__ import annotations

import re
import unicodedata
from collections import Counter, defaultdict
from dataclasses import dataclass
from typing import Literal

from fastapi import APIRouter, File, HTTPException, UploadFile
from pydantic import BaseModel

from terminator.api.word_style import NS, UPLOAD_LIMIT, W, _get, read_word_package, word_style_from_parts

_OOXML = "{" + W + "}"
_MC = "{http://schemas.openxmlformats.org/markup-compatibility/2006}"
_HEADING = re.compile(r"(?:heading|标题)([1-9])")
_CAPTION = re.compile(r"^(表|图)\s*\d+(?:(?:[-—–.]|\s*之\s*)\d+)*[ \t：:　]+")
_ORDINAL = re.compile(r"^(?:第[一二三四五六七八九十百\d]+[章节篇部]\s*|[一二三四五六七八九十百]+[、.．]\s*|\d+(?:[.．]\d+)*(?:[、.．]|\s+)\s*)")
_MAX_SECTIONS = 260
_MAX_OBJECTS = 1600


class WordObject(BaseModel):
    kind: Literal["table", "visual", "nested"]
    caption: str | None = None
    xmlRows: int | None = None
    repeatRows: int | None = None
    repeatedLabels: list[str] | None = None


class WordSectionSide(BaseModel):
    order: int
    path: list[str]
    level: int | None = None
    objects: list[WordObject]


class WordSectionReview(BaseModel):
    state: Literal["matched", "reference_only", "delivery_only", "ambiguous"]
    reference: WordSectionSide | None = None
    delivery: WordSectionSide | None = None
    findings: list[str]


class WordLayoutReview(BaseModel):
    label: str
    reference: str | None = None
    delivery: str | None = None
    state: Literal["same", "different", "manual"]


class WordCompareResult(BaseModel):
    sections: list[WordSectionReview]
    layout: list[WordLayoutReview]
    referenceTotals: dict[str, int]
    deliveryTotals: dict[str, int]
    warnings: list[str]


def _normal(value: str) -> str:
    text = unicodedata.normalize("NFKC", value.strip()).casefold()
    return " ".join(_ORDINAL.sub("", text, count=1).split())


def _caption_key(value: str) -> str:
    text = unicodedata.normalize("NFKC", value.strip()).casefold()
    return " ".join(_CAPTION.sub("", text, count=1).split())


def _text(node, limit: int) -> str:
    pieces = []
    remaining = limit + 1
    for element in node.iter(_OOXML + "t"):
        text = (element.text or "")[:remaining]
        if text:
            pieces.append(text)
            remaining -= len(text)
            if remaining <= 0:
                break
    value = " ".join("".join(pieces).split())
    return value[:limit] + "…" if len(value) > limit else value


def _flag(row, path: str) -> bool:
    return row.find(path, namespaces=NS) is not None and (_get(row, path) or "1").lower() not in {
        "0", "false", "off",
    }


def _paragraph_kinds(styles):
    options = {s.get(_OOXML + "styleId"): s for s in styles.findall("w:style", namespaces=NS)
               if s.get(_OOXML + "type") == "paragraph" and s.get(_OOXML + "styleId")}
    result = {}
    for key in options:
        visit = key
        seen = set()
        while visit in options and visit not in seen and len(seen) < 24:
            seen.add(visit)
            entry = options[visit]
            name = (_get(entry, "w:name") or visit).casefold().replace(" ", "")
            hint = _HEADING.fullmatch(name)
            direct = _get(entry, "w:pPr/w:outlineLvl")
            if direct in {str(i) for i in range(9)}:
                result[key] = int(direct) + 1
                break
            if hint:
                result[key] = int(hint[1])
                break
            if name in {"caption", "题注"}:
                result[key] = "caption"
                break
            if name in {"title", "标题"}:
                result[key] = "title"
                break
            visit = _get(entry, "w:basedOn")
    return result


def _blocks(element):
    for node in element:
        if node.tag in {_OOXML + "p", _OOXML + "tbl"}:
            yield node
        elif node.tag == _OOXML + "sdt":
            inner = node.find("w:sdtContent", namespaces=NS)
            if inner is not None:
                yield from _blocks(inner)
        elif node.tag in {_OOXML + "customXml", _OOXML + "ins"}:
            yield from _blocks(node)


def _pictures(node):
    for child in node:
        if child.tag in {_OOXML + "drawing", _OOXML + "pict"}:
            yield child
        elif child.tag == _MC + "AlternateContent":
            # A modern representation and its compatibility fallback count once.
            candidate = child.find(_MC + "Choice")
            if candidate is None:
                candidate = child.find(_MC + "Fallback")
            if candidate is not None:
                yield from _pictures(candidate)
        elif child.tag not in {_OOXML + "del", _OOXML + "moveFrom"}:
            yield from _pictures(child)


def _table(node, caption=None):
    native_caption = _get(node, "w:tblPr/w:tblCaption")
    if native_caption:
        caption = " ".join(native_caption.split())[:140] or caption
    rows = node.findall("w:tr", namespaces=NS)
    # The first uninterrupted run of marked rows is what Word may repeat.
    repeated = []
    for row in rows:
        if not _flag(row, "w:trPr/w:tblHeader"):
            break
        repeated.append(row)
    labels = []
    for i, row in enumerate(repeated[:5]):
        cells = row.findall("w:tc", namespaces=NS)
        values = [_text(cell, 65) for cell in cells[:14]]
        # DAT materializes the repeated title/context as a documented spanning row.
        if i == 0 and len(cells) == 1 and " · 本表展示 " in (context := _text(cells[0], 190)):
            caption = caption or context.split(" · 本表展示 ", 1)[0][:140]
            continue
        labels.extend(value for value in values if value)
    return WordObject(kind="table", caption=caption, xmlRows=len(rows), repeatRows=len(repeated),
                      repeatedLabels=labels)


def _layout_wrapper(node):
    """Only recognize the established DAT borderless one-row layout, not general tables."""
    rows = node.findall("w:tr", namespaces=NS)
    borders = node.find("w:tblPr/w:tblBorders", namespaces=NS)
    if len(rows) != 1 or len(rows[0].findall("w:tc", namespaces=NS)) < 2 or borders is None:
        return False
    cells = rows[0].findall("w:tc", namespaces=NS)
    return (all(_get(borders, f"w:{side}") == "nil"
                for side in ("top", "left", "bottom", "right", "insideH", "insideV"))
            and sum(next(_pictures(cell), None) is not None or cell.find("w:tbl", namespaces=NS) is not None
                    for cell in cells) >= 2)



def _inventory(document, styles):
    body = document.find("w:body", namespaces=NS)
    if body is None:
        raise ValueError("Word 文件没有可读取的正文结构")
    names = _paragraph_kinds(styles)
    sections = [WordSectionSide(order=0, path=[], objects=[])]
    stack: list[tuple[int, str]] = []
    pending: tuple[str | None, str] | None = None
    after_visual = False
    count = 0
    flags = set()

    def push(item):
        nonlocal pending, count, after_visual
        if pending and (pending[0] is None or pending[0] == item.kind):
            if not item.caption:
                item.caption = pending[1]
        pending = None
        after_visual = False
        sections[-1].objects.append(item)
        count += 1
        if count > _MAX_OBJECTS:
            raise ValueError("图表对象过多，请按章拆分 Word 后核对")

    def elements(nodes, *, top=False):
        nonlocal pending, after_visual
        for block in nodes:
            if block.tag == _OOXML + "p":
                style = _get(block, "w:pPr/w:pStyle")
                outline = _get(block, "w:pPr/w:outlineLvl")
                name = names.get(style)
                if outline in {str(i) for i in range(9)}:
                    name = int(outline) + 1
                direct = _HEADING.fullmatch((style or "").casefold().replace(" ", ""))
                if name is None and direct:
                    name = int(direct[1])
                if top and isinstance(name, int):
                    title = _text(block, 140)
                    if title:
                        while stack and stack[-1][0] >= name:
                            stack.pop()
                        stack.append((name, title))
                        if len(sections) >= _MAX_SECTIONS:
                            raise ValueError("章节较多，请按章拆分 Word 后核对")
                        sections.append(WordSectionSide(order=len(sections), path=[x[1] for x in stack],
                                                        level=name, objects=[]))
                        pending = None
                        after_visual = False
                        continue
                visuals = tuple(_pictures(block))
                if visuals:
                    for _ in visuals:
                        push(WordObject(kind="visual"))
                    after_visual = True
                    continue
                text = _text(block, 140)
                if not text:
                    continue
                caption = _CAPTION.match(text)
                if caption or name == "caption":
                    kind = ("table" if caption[1] == "表" else "visual") if caption else None
                    last = sections[-1].objects[-1] if sections[-1].objects else None
                    # A figure caption often follows the picture. Do not bind a table
                    # title to an earlier table because the next one has not started.
                    if after_visual and kind in (None, "visual") and last is not None and last.kind == "visual" and not last.caption:
                        last.caption = text
                        pending = None
                    else:
                        pending = (kind, text)
                else:
                    pending = None
                after_visual = False
            else:
                if _layout_wrapper(block):
                    flags.add("已识别并排版式容器；其中的图和内嵌表按列顺序列出，不把容器算成数据表")
                    for cell in block.findall("w:tr/w:tc", namespaces=NS):
                        pending = None
                        after_visual = False
                        elements(_blocks(cell))
                    pending = None
                    after_visual = False
                else:
                    push(_table(block))
                    if next(_pictures(block), None) is not None or block.find(".//w:tbl", namespaces=NS) is not None:
                        push(WordObject(kind="nested"))
                        flags.add("普通表格里的嵌套对象需人工核对，不在顶层图表总数中推断")

    elements(_blocks(body), top=True)
    return sections, sorted(flags)


def _summary(sections):
    counter = Counter(obj.kind for section in sections for obj in section.objects)
    return {"sections": len(sections) - 1, "tables": counter["table"], "visuals": counter["visual"],
            "nested": counter["nested"]}


def _section_key(side: WordSectionSide):
    return tuple(_normal(x) for x in side.path)


def _section_changes(a: WordSectionSide, b: WordSectionSide) -> list[str]:
    findings = []
    if _section_key(a) != _section_key(b):
        findings.append("标题相同但上级路径不同；需核对归属")
    if a.order != b.order:
        findings.append("所在文档的章节位置不同；新增或删除其他章节也会改变位置")
    labels = {"table": "表格", "visual": "图形或图片", "nested": "待核对的嵌套对象"}
    for kind, label in labels.items():
        left = sum(x.kind == kind for x in a.objects)
        right = sum(x.kind == kind for x in b.objects)
        if left != right:
            findings.append(f"{label}：参考 {left}，成品 {right}")
    if tuple(x.kind for x in a.objects) != tuple(x.kind for x in b.objects):
        findings.append("图表类型顺序不同")
    def captions(side):
        return [x.caption for x in side.objects if x.caption]
    if captions(a) != captions(b):
        findings.append("可识别的题注文字或出现顺序不同")
    left_by_title = defaultdict(list)
    right_by_title = defaultdict(list)
    for side, index in ((a, left_by_title), (b, right_by_title)):
        for obj in side.objects:
            if obj.kind == "table" and obj.caption:
                index[_caption_key(obj.caption)].append(obj)
    for name, left in left_by_title.items():
        right = right_by_title.get(name, [])
        if len(left) != 1 or len(right) != 1:
            continue
        x, y = left[0], right[0]
        if x.xmlRows != y.xmlRows or x.repeatRows != y.repeatRows:
            findings.append(f"表「{x.caption}」的原生行数或重复表头行数不同")
        if x.repeatedLabels != y.repeatedLabels:
            findings.append(f"表「{x.caption}」的可读取重复表头内容不同")
    if any(obj.kind == "table" and not obj.caption for s in (a, b) for obj in s.objects):
        findings.append("有未识别题注的表格；两侧结构可看，未自动认作同一张表")
    return findings


def _pair_sections(a, b):
    by_a, by_b = Counter(_section_key(x) for x in a), Counter(_section_key(x) for x in b)
    title_a = Counter(key[-1] for x in a if (key := _section_key(x)))
    title_b = Counter(key[-1] for x in b if (key := _section_key(x)))
    right_by_path = {_section_key(x): x for x in b if by_b[_section_key(x)] == 1}
    right_by_title = {key[-1]: x for x in b if (key := _section_key(x)) and title_b[key[-1]] == 1}
    # Reserve exact paths first so an earlier fallback cannot steal a better match.
    matches = {x.order: right_by_path[_section_key(x)] for x in a
               if by_a[_section_key(x)] == 1 and _section_key(x) in right_by_path}
    used = {x.order for x in matches.values()}
    for x in a:
        key = _section_key(x)
        if x.order in matches or not key or title_a[key[-1]] != 1:
            continue
        target = right_by_title.get(key[-1])
        if target is not None and target.order not in used:
            matches[x.order] = target
            used.add(target.order)
    review = []
    for x in a:
        y = matches.get(x.order)
        if not (x.path or x.objects or (y and y.objects)):
            continue
        if y is not None:
            review.append(WordSectionReview(state="matched", reference=x, delivery=y,
                                            findings=_section_changes(x, y)))
        else:
            key = _section_key(x)
            ambiguous = bool(key and title_b[key[-1]])
            review.append(WordSectionReview(state="ambiguous" if ambiguous else "reference_only", reference=x,
                                            findings=["同名章节无法可靠配对" if ambiguous else "没有找到可配对的成品标题"]))
    for y in b:
        if y.order in used or not (y.path or y.objects):
            continue
        key = _section_key(y)
        ambiguous = bool(key and title_a[key[-1]])
        condition = "ambiguous" if ambiguous else "delivery_only"
        review.append(WordSectionReview(state=condition, delivery=y,
                                        findings=["同名章节无法可靠配对" if ambiguous else "没有找到可配对的参考稿标题"]))
    return review


_STYLE_FIELDS = {
    "asiatype": "中文字体", "latin": "西文字体", "size": "字号（磅）",
    "align": "对齐", "bold": "加粗", "space_before_pt": "段前（磅）",
    "space_after_pt": "段后（磅）", "first_line_chars": "首行缩进（字）",
    "line_spacing": "倍数行距", "line_spacing_pt": "固定行距（磅）",
}


def _values(style):
    result = {}
    if style.page:
        result["纸张"] = style.page.size
        if style.page.margin_cm:
            result["页边距（上／下／左／右，厘米）"] = style.page.margin_cm
    if style.footer:
        result["页码字段"] = style.footer.page_number
    for title, font in [("正文", style.body), *((f"第 {i} 级标题", style.headings.get(i)) for i in range(1, 5))]:
        if font is None:
            continue
        for field, label in _STYLE_FIELDS.items():
            value = getattr(font, field)
            if value is not None:
                result[f"{title} · {label}"] = value
    return {k: v for k, v in result.items() if v is not None}


def _same_layout(a, b):
    left, right = _values(a), _values(b)

    def display(value):
        if isinstance(value, bool):
            return "有" if value else "无"
        if isinstance(value, list):
            return " / ".join(f"{x:g}" for x in value)
        return str(value) if value is not None else None

    return [WordLayoutReview(label=k, reference=display(left.get(k)), delivery=display(right.get(k)),
                             state=("manual" if k not in left or k not in right else
                                    "same" if left[k] == right[k] else "different"))
            for k in dict.fromkeys((*left, *right))]


def _inspect(raw):
    with read_word_package(raw) as (archive, document, styles):
        sections, warnings = _inventory(document, styles)
        layout = word_style_from_parts(archive, document, styles)
    return sections, layout, warnings


def compare_word_documents(reference: bytes, delivery: bytes) -> WordCompareResult:
    results = []
    for label, raw in (("参考稿", reference), ("成品", delivery)):
        try:
            results.append(_inspect(raw))
        except ValueError as exc:
            raise ValueError(f"{label}：{exc}") from None
    (a, left, a_warnings), (b, right, b_warnings) = results
    warnings = [
        "这是结构对照，不核验正文语义、业务数字、统计范围、图片内容或最终分页。原生表行数包含表头、合并前的原生行及空白行，不能据此推断业务总量。",
        "只使用可识别的标题、题注、重复表头和共同版式值；未识别章节标题、实际表题归属、字体安装、长表续页及横竖版混排需要打开两份 Word 人工核对。",
    ]
    if len(a) == 1 or len(b) == 1:
        warnings.append("至少一份文档没有可识别的标题层级，未把普通正文猜成章节")
    return WordCompareResult(sections=_pair_sections(a, b), layout=_same_layout(left, right),
                             referenceTotals=_summary(a), deliveryTotals=_summary(b),
                             warnings=list(dict.fromkeys(warnings + a_warnings + b_warnings)))


router = APIRouter()


@router.post("/api/word-style/compare", response_model=WordCompareResult, response_model_exclude_none=True)
def compare_word_style(reference: UploadFile = File(...), delivery: UploadFile = File(...)) -> WordCompareResult:
    for label, file in (("参考稿", reference), ("成品", delivery)):
        if not (file.filename or "").lower().endswith(".docx"):
            raise HTTPException(400, f"{label}：请选择 .docx 文件")
    try:
        return compare_word_documents(reference.file.read(UPLOAD_LIMIT + 1), delivery.file.read(UPLOAD_LIMIT + 1))
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from None
