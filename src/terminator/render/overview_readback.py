"""Read explicitly bound overview fields from the actual published chapter opening."""
from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass
from pathlib import Path

from terminator.config.fact_references import OVERVIEW_REF
from terminator.render.authored_claims import manual_claims
from terminator.render.finding_references import resolve_fact_fields
from terminator.render.renderers_core import _find_metric_result

_MAX_CHAPTERS = 24
_MAX_PARAGRAPHS = 12
_MAX_FIELDS = 24
_MAX_SOURCE = 4000
_MAX_VALUE = 240
_MARKUP = re.compile(r"[<>{}|\[\]*_`\\\r\n\t]")
_BLOCK = re.compile(r"^(?:[#>!]|[-+]\s|[0-9]+[.)]\s)")
_PARA_BREAK = re.compile(r"\n[ \t]*\n")


@dataclass(frozen=True)
class ParagraphBaseline:
    literals: tuple[str, ...]
    values: tuple[str | None, ...]


@dataclass(frozen=True)
class OverviewTarget:
    fmt: str
    key: str
    heading_level: int
    preface: str
    available: bool = True
    archive: bool = False
    archive_period: str = ""


@dataclass(frozen=True)
class PublishedOverview:
    chapter_id: str
    title: str
    paragraphs: tuple[ParagraphBaseline, ...]
    targets: tuple[OverviewTarget, ...]

    def receipt(self, fmt, status, reason, *, path=None, number=0, fields=0):
        name = f"章节概要 · 第 {number} 段" if number else "章节概要"
        return {
            "sectionId": self.chapter_id[:140], "sectionTitle": self.title[:240], "kind": "overview",
            "table": name, "sheet": "", "format": fmt, "file": path.name[:200] if path else "",
            "status": status, "rows": fields, "reason": reason,
        }


def _freeze(source, lookup, display):
    paragraphs = _PARA_BREAK.split(source.strip())
    if (len(source) > _MAX_SOURCE or len(paragraphs) > _MAX_PARAGRAPHS
            or len(tuple(OVERVIEW_REF.finditer(source))) > _MAX_FIELDS):
        raise ValueError("章节概要超过自动回读的段落、长度或字段上限")
    suffix = "〔手写内容待核对〕" if manual_claims(source, OVERVIEW_REF, scope="overview") else ""
    result = []
    for index, paragraph in enumerate(paragraphs):
        literals, values, cursor = [], [], 0
        if paragraph != paragraph.strip() or _BLOCK.match(paragraph):
            raise ValueError("仅自动核对普通概要段落，列表或自定义排版未核对")
        for match in OVERVIEW_REF.finditer(paragraph):
            literals.append(paragraph[cursor:match.start()])
            expected = resolve_fact_fields(match[0], OVERVIEW_REF, lookup, display=display, overview=True)
            value = expected["text"]
            values.append(value if not expected["issues"] and 0 < len(value) <= _MAX_VALUE
                          and not _MARKUP.search(value) else None)
            cursor = match.end()
        literals.append(paragraph[cursor:] + (suffix if index == len(paragraphs) - 1 else ""))
        if any(_MARKUP.search(literal) for literal in literals) or any(not part.strip() for part in literals[1:-1]):
            raise ValueError("含复杂排版、其他占位符或相邻字段，不能可靠定位概要绑定值")
        result.append(ParagraphBaseline(tuple(literals), tuple(values)))
    return tuple(result)


def prepare_overviews(profile, spec, formats, report):
    """Freeze the reference values first; the readers never use rendered input or raw metrics."""
    render = profile.get("render") or {}
    configured = (render.get("content_templates") or {}).get("chapter_overviews") or {}
    if not isinstance(configured, dict):
        return [], []
    selected = [chapter for chapter in spec.chapters
                if isinstance(source := configured.get(chapter.id), str) and OVERVIEW_REF.search(source)]
    if not selected:
        return [], []

    from terminator.render.docx_style import DocxConfig
    from terminator.render.markdown import _build_filename_vars, _resolve_filename

    display = render.get("number_display")
    filename_vars = _build_filename_vars(report)
    preface = _resolve_filename(str((profile.get("report") or {}).get("title") or ""), filename_vars)
    archive_layout = (render.get("markdown") or {}).get("layout") == "archive"
    formal = DocxConfig.from_profile(profile).formal
    plans, checks = [], []

    def lookup(metric):
        data = _find_metric_result(report, metric)
        return {} if data.get("_error") else data

    for index, chapter in enumerate(selected[:_MAX_CHAPTERS + 1]):
        heading = str(chapter.title)
        locator = PublishedOverview(str(chapter.id), heading, (), ())
        if index == _MAX_CHAPTERS:
            checks.append(locator.receipt("binding", "manual", "超过本次章节概要核对上限，其余未核对"))
            break
        try:
            if (not heading or heading != heading.strip() or len(heading) > 240 or _MARKUP.search(heading)
                    or sum(other.title == chapter.title for other in spec.chapters) != 1):
                raise ValueError("需要唯一且可定位的章节标题，同名或特殊标题不自动核对")
            paragraphs = _freeze(configured[chapter.id], lookup, display)
            targets = tuple(
                OverviewTarget(fmt, item.key, 1 if item.chapter_id else 2,
                               preface if item.chapter_id and (fmt == "markdown" or fmt == "docx" and formal) else "",
                               available=fmt != "html" or any(section.renderer != "daily_title" for section in chapter.sections),
                               archive=archive_layout and fmt == "markdown" and bool(item.chapter_id),
                               archive_period=filename_vars["report_period"])
                for fmt, items in formats for item in items
                if not item.chapter_id or item.chapter_id == chapter.id
            )
            if not targets:
                raise ValueError("未配置可读回的正文成品")
            plans.append(PublishedOverview(locator.chapter_id, heading, paragraphs, targets))
        except ValueError as exc:
            checks.append(locator.receipt("binding", "manual", str(exc)))
    return plans, checks


def _inline(token):
    if token is None or token.type != "inline":
        return None
    permitted = {"text", "strong_open", "strong_close", "em_open", "em_close"}
    if any(child.type not in permitted for child in token.children or ()):
        return None
    return "".join(child.content for child in token.children or () if child.type == "text")


def _markdown_blocks(path):
    from markdown_it import MarkdownIt

    tokens = MarkdownIt("commonmark").enable("table").parse(path.read_text(encoding="utf-8"))
    result = []
    for i, token in enumerate(tokens):
        if token.type == "heading_open" and token.level == 0:
            result.append((token.tag, _inline(tokens[i + 1])))
        elif token.type == "paragraph_open" and token.level == 0:
            result.append(("p", _inline(tokens[i + 1])))
        elif token.type == "blockquote_open" and token.level == 0:
            if [part.type for part in tokens[i+1:i+5]] == ["paragraph_open", "inline", "paragraph_close", "blockquote_close"]:
                result.append(("quote", _inline(tokens[i + 2])))
            else:
                result.append(("other", None))
        elif token.type == "bullet_list_open" and token.level == 0:
            result.append(("bullets", None))
        elif token.level == 0 and token.type in ("ordered_list_open", "table_open",
                                                   "html_block", "hr", "code_block", "fence"):
            result.append(("other", None))
    return result


def _word_blocks(path):
    from docx import Document
    from docx.oxml.ns import qn
    from docx.text.paragraph import Paragraph

    doc = Document(path)
    result = []
    for element in doc.element.body:
        if element.tag != qn("w:p"):
            if element.tag != qn("w:sectPr"):
                result.append(("other", None))
            continue
        paragraph = Paragraph(element, doc._body)
        if paragraph.style.style_id in ("Heading1", "Heading2", "Heading3", "Heading4"):
            result.append(("h" + paragraph.style.style_id[-1], paragraph.text))
            continue
        prop = paragraph._p.pPr
        shade = prop.find(qn("w:shd")) if prop is not None else None
        # A chapter-only formal Word export puts the report title in a native callout.
        if shade is not None and shade.get(qn("w:fill")) == "EEF4FF":
            result.append(("quote", paragraph.text))
        elif paragraph.style.style_id == "Normal":
            result.append(("p", paragraph.text))
        else:
            result.append(("other", None))
    return result


def _html_overviews(path):
    from lxml import html

    root = html.fromstring(path.read_bytes())
    result = []
    for section in root.xpath("//section[contains(concat(' ',normalize-space(@class),' '),' chapter-overview ')]"):
        titles = section.xpath("./h1")
        if len(titles) == 1:
            paragraphs = section.xpath("./p[contains(concat(' ',normalize-space(@class),' '),' overview ')]")
            result.append((titles[0].text_content(), [item.text_content() if len(item) == 0 else None
                                                     for item in paragraphs]))
    return result


def _locate(structure, target, title, count):
    if target.fmt == "html":
        matches = [paragraphs for heading, paragraphs in structure if heading == title]
        return matches, False
    tag = f"h{target.heading_level}"
    starts = [i + 1 for i, (kind, value) in enumerate(structure) if kind == tag and value == title]
    if len(starts) != 1:
        return [None] * len(starts), False
    cursor = starts[0]
    if target.archive:
        if target.archive_period:
            if structure[cursor:cursor + 1] != [("quote", "数据覆盖 " + target.archive_period)]:
                return [], True
            cursor += 1
        # Publication adds an index ahead of the chapter-only intro in archive layouts.
        if structure[cursor:cursor + 2] == [("p", "章节索引"), ("bullets", None)]:
            cursor += 2
    if target.preface:
        if cursor >= len(structure) or structure[cursor] != ("quote", target.preface):
            return [], True
        cursor += 1
    paragraphs = []
    for kind, text in structure[cursor:cursor + count]:
        if kind not in (("p", "quote") if target.fmt == "markdown" else ("p",)):
            break
        paragraphs.append(text)
    return [paragraphs], False


def _compare(baseline, visible):
    if visible is None or not re.fullmatch(r"[^\r\n]{0,4500}", visible):
        return "manual", "实际段落使用了不能可靠读回的排版", False
    first, *middle, last = baseline.literals
    if not visible.startswith(first) or not visible.endswith(last) or len(visible) < len(first) + len(last):
        return "manual", "该段文字框架与概要模板不同，不能可靠定位绑定值", False
    body = visible[len(first):len(visible) - len(last) if last else None]
    if any(body.count(separator) != expected for separator, expected in Counter(middle).items()):
        return "manual", "段内字段分隔不唯一，未猜测实际绑定值", False
    actual = []
    for separator in middle:
        value, sep, body = body.partition(separator)
        if not sep:
            return "manual", "找不到段内字段的位置，未猜测实际绑定值", False
        actual.append(value)
    actual.append(body)
    for number, (got, expected) in enumerate(zip(actual, baseline.values, strict=True), 1):
        if expected is not None and got != expected:
            return "mismatch", f"第 {number} 个可定位的绑定值与生成前的指标不一致", True
    if None in baseline.values:
        return "manual", "本段含未取到或不支持的绑定值，未判整段相符", True
    return "verified", "实际成品的绑定值相符；不核对句子的统计解释", True


def read_overview(overview, target, path: Path | None, cache, max_bytes):
    fmt = target.fmt
    if path is None or not path.is_file():
        return [overview.receipt(fmt, "mismatch", "未找到已配置的成品文件")]
    if not target.available:
        return [overview.receipt(fmt, "manual", "本章无正文小节可定位，未自动核对 HTML 概要", path=path)]
    try:
        if path.stat().st_size > max_bytes:
            return [overview.receipt(fmt, "manual", "成品超出自动回读大小上限", path=path)]
        key = ("overview-" + fmt, path)
        if key not in cache:
            cache[key] = {"markdown": _markdown_blocks, "docx": _word_blocks, "html": _html_overviews}[fmt](path)
        matches, ambiguous_preface = _locate(cache[key], target, overview.title, len(overview.paragraphs))
        if ambiguous_preface or len(matches) > 1:
            return [overview.receipt(fmt, "manual", "成品章节标题或导语不能唯一定位概要", path=path)]
        if not matches:
            return [overview.receipt(fmt, "mismatch", "实际成品找不到配置的章节概要", path=path)]
        actual = matches[0]
        if len(actual) < len(overview.paragraphs):
            return [overview.receipt(fmt, "mismatch", "实际成品中章节概要段落缺失", path=path)]
        result = []
        active = True
        for index, baseline in enumerate(overview.paragraphs, 1):
            text = actual[index - 1]
            # An altered unbound preceding paragraph can shift the positions. It
            # is context only; never issue a verification for its authored text.
            if not baseline.values:
                active = active and text == baseline.literals[0]
                continue
            if active:
                status, reason, active = _compare(baseline, text)
            else:
                status, reason = "manual", "前段结构不一致，无法可靠定位本段绑定值"
            result.append(overview.receipt(fmt, status, reason, path=path, number=index, fields=len(baseline.values)))
        return result
    except Exception:  # A bad export must not block the delivery or other formats.
        return [overview.receipt(fmt, "manual", "无法可靠回读该成品，文件仍可下载", path=path)]
