"""Offline reading of finished reports. Never render uploaded markup or resolve links."""

from __future__ import annotations

import base64
import io
import re
import zipfile
from copy import deepcopy
from pathlib import Path

from lxml import etree, html
from markdown_it import MarkdownIt
from PIL import Image

from terminator.render.raster_evidence import MAX_HEIGHT, MAX_RASTER, MAX_WIDTH, URI


def safe_picture(data: bytes) -> str:
    if len(data) > 2_000_000:
        return ""
    try:
        with Image.open(io.BytesIO(data), formats=["PNG", "JPEG"]) as image:
            if image.width * image.height > 8_000_000:
                return ""
            image.thumbnail((MAX_WIDTH, MAX_HEIGHT))
            rgb = image.convert("RGB")
            for quality in (85,65,45):
                buf = io.BytesIO()
                rgb.save(buf, format="JPEG", quality=quality)
                data = buf.getvalue()
                if len(data) <= MAX_RASTER:
                    return URI + base64.b64encode(data).decode()
            return ""
    except Exception:
        return ""


def _markdown(source, add):
    lines = source.split("\n")
    tokens = MarkdownIt("commonmark", {"html": False}).enable("table").parse(source)
    stack = []
    for i, token in enumerate(tokens):
        if token.nesting == -1:
            stack.pop()
        if token.nesting == 1:
            stack.append(token.tag)
        if not token.map or token.type not in ("inline", "fence", "code_block", "table_open"):
            continue
        start, stop = token.map
        original = "\n".join(lines[start:stop])
        pos = f"行 {start + 1}–{stop}"
        if token.type == "table_open":
            rows = []
            for j in range(i + 1, len(tokens)):
                cell = tokens[j]
                if cell.type == "table_close":
                    break
                if cell.type == "tr_open":
                    rows.append([])
                if cell.type == "inline":
                    rows[-1].append(cell.content.replace(r"\|", "|"))
            note = "表内图片未读取" if "![" in original else ""
            for line in lines[start + 2 : stop]:
                cells = re.split(r"(?<!\\)\|", line.strip().strip("|"))
                if len(cells) != len(rows[0]):
                    note = "表格行列不齐，请核对原文"
            add(pos, "表格", original, rows=rows, note=note)
        elif token.type in ("fence", "code_block"):
            add(pos, "代码示例", original)
        elif token.type == "inline" and "table" not in stack:
            note = ""
            kind = "列表" if "li" in stack else "引用" if "blockquote" in stack else "正文"
            level = int(stack[-1][1]) if stack and re.fullmatch("h[1-6]", stack[-1]) else 0
            if any(c.type == "image" for c in token.children) or "![" in original:
                note = "图片未读取，请补充原图或静态稿"
            elif re.search(r"(?m)^\s*\||\|\s*:?-{2}", original):
                note = "疑似不完整表格，按原文保留"
            inline = token.children or []
            plain = not note and all(t.type in ("text","strong_open","strong_close","softbreak") for t in inline)
            emphasis, bold = [], False
            text = token.content
            if plain:
                spans = []
                for t in inline:
                    if t.type in ("strong_open","strong_close"):
                        bold = t.type == "strong_open"
                    elif t.type == "text":
                        spans.append(t.content)
                        if bold and t.content.strip():
                            emphasis.append(t.content.strip())
                    else:
                        spans.append("\n")
                text = "".join(spans)
            add(pos, kind, original, level=level, note=note, text=text, emphasis=emphasis)


def _html(source, add):
    root = html.document_fromstring(source, parser=html.HTMLParser(no_network=True))

    def visit(node):
        tag = node.tag
        if not isinstance(tag, str) or tag == "head":
            return
        pos = f"行 {node.sourceline} · {tag}"
        if tag in ("style", "link", "meta", "base"):
            return
        if (
            tag
            in ("script", "form", "iframe", "object", "embed", "canvas", "svg", "video", "audio", "template")
            or "hidden" in node
        ):
            add(pos, "受限对象", tag, note="活动、隐藏或动态内容未读取，请补充静态稿")
            return
        if tag == "img":
            url = node.get("src", "")
            pic = ""
            if re.match(r"data:image/(png|jpeg);base64,", url):
                try:
                    pic = safe_picture(base64.b64decode(url.split(",", 1)[1], validate=True))
                except ValueError:
                    pass
            add(
                pos,
                "图片",
                node.get("alt") or "图片",
                image=pic,
                note="" if pic else "外链或不支持的图片未读取，请补充原图",
            )
            return
        if tag in ("h1", "h2", "h3", "h4", "h5", "h6", "p", "li", "blockquote", "figcaption", "pre", "table"):
            clone = deepcopy(node)
            for obj in clone.xpath(
                ".//script|.//style|.//form|.//iframe|.//object|.//embed|.//canvas|.//svg|.//video|.//audio|.//template|.//*[@hidden]|.//img"
            ):
                if obj.getparent() is not None:
                    visit(obj)
                    obj.drop_tree()
            rows = (
                [[c.text_content().strip() for c in row.xpath("./th|./td")] for row in clone.xpath(".//tr")]
                if tag == "table"
                else []
            )
            text = clone.text_content().strip()
            if text or rows:
                add(
                    pos,
                    {
                        "li": "列表",
                        "blockquote": "引用",
                        "table": "表格",
                        "figcaption": "图题",
                        "pre": "代码示例",
                    }.get(tag, "正文"),
                    text,
                    rows=rows,
                    level=int(tag[1]) if tag.startswith("h") else 0,
                    emphasis=[e.text_content().strip() for e in clone.xpath(".//strong|.//b")],
                )
            return
        if (node.text or "").strip():
            add(pos, "正文", node.text.strip())
        for child in node:
            visit(child)
            if (child.tail or "").strip():
                add(pos, "正文", child.tail.strip())

    visit(root)


def _word(data, add):
    ns = {
        "w": "http://schemas.openxmlformats.org/wordprocessingml/2006/main",
        "r": "http://schemas.openxmlformats.org/officeDocument/2006/relationships",
        "a": "http://schemas.openxmlformats.org/drawingml/2006/main",
    }
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        if len(archive.filelist) > 2000 or sum(f.file_size for f in archive.filelist) > 32_000_000:
            raise ValueError

        def xml(path):
            return etree.fromstring(
                archive.read(path), etree.XMLParser(resolve_entities=False, no_network=True, load_dtd=False)
            )

        def query(item, path):
            return item.xpath(path, namespaces=ns)

        def content(item):
            return "".join(query(item, ".//w:t/text()")).strip()

        parts = archive.namelist()
        links = {}
        if "word/_rels/document.xml.rels" in parts:
            for rel in xml("word/_rels/document.xml.rels"):
                target = rel.get("Target", "")
                if rel.get("TargetMode") != "External" and re.fullmatch(r"media/[\w.-]+", target):
                    links[rel.get("Id")] = "word/" + target
        body = query(xml("word/document.xml"), "./w:body")[0]
        for i, node in enumerate(body, 1):
            pos = f"正文 · 对象 {i}"
            text = content(node)
            if query(node, "self::w:tbl"):
                rows = [[content(c) for c in query(row, "./w:tc")] for row in query(node, "./w:tr")]
                merged = query(
                    node, ".//w:gridSpan|.//w:vMerge|.//w:hMerge|.//w:tbl|.//w:drawing|.//w:object"
                )
                add(pos, "表格", text, rows=rows, note="合并单元格或嵌套对象，请对照原件" if merged else "")
            elif query(node, "self::w:p"):
                style = next(iter(query(node, "./w:pPr/w:pStyle/@w:val")), "")
                title = re.fullmatch(r"(?:Heading|标题)\s*([1-9])", style, re.I)
                if text:
                    caption = style in ("Caption", "题注", "TableNote")
                    label = "表注" if caption and (style == "TableNote" or text.startswith("表注")) else "图题" if caption else "正文"
                    bold = [
                        content(run) for run in query(node,".//w:r[w:rPr/w:b[not(@w:val='0' or @w:val='false' or @w:val='off')]]")
                    ]
                    add(pos, label, text, level=int(title[1]) if title else 0, emphasis=bold)
                for drawing in query(node, ".//w:drawing"):
                    link = next(iter(query(drawing, ".//a:blip/@r:embed")), None)
                    part = links.get(link)
                    pic = safe_picture(archive.read(part)) if part and part in parts else ""
                    add(
                        pos,
                        "图片",
                        "原文插图",
                        image=pic,
                        note="" if pic else "外链或不可编辑图形，需对照原件",
                    )
                if query(node, ".//w:object|.//w:pict|.//w:txbxContent|.//w:fldSimple|.//w:instrText"):
                    add(pos, "嵌入对象", text or "不可编辑对象", note="文本框、域或嵌入对象，请对照原件")
                for num in query(node, ".//w:footnoteReference/@w:id"):
                    add(pos, "脚注引用", f"脚注 {num}")
            elif not query(node, "self::w:sectPr"):
                add(pos, "其他对象", text or "不可编辑对象", note="归属待人工确认")
        for path in parts:
            if re.fullmatch(r"word/(header\d+|footer\d+|footnotes|endnotes)\.xml", path):
                for i, item in enumerate(xml(path), 1):
                    if content(item):
                        ref = item.get("{" + ns["w"] + "}id", str(i))
                        add(f"{path} · {ref}", "页眉页脚" if "notes" not in path else "注释", content(item))


def read_report(name: str, data: bytes) -> list[dict]:
    blocks = []
    size = 0

    def add(position, kind, original, *, text=None, rows=None, image="", level=0, note="", emphasis=None):
        nonlocal size
        emphasis = [t for t in (emphasis or [])[:30] if 0 < len(t) <= 240]
        size += len(original) + len(image) + sum(len(cell) + 5 for row in rows or [] for cell in row) + sum(map(len,emphasis))
        if len(blocks) >= 1500 or size > 4_000_000:
            raise ValueError
        blocks.append(
            dict(
                position=position,
                kind=f"{level} 级标题" if level else kind,
                original=original,
                text=text or original,
                rows=rows or [],
                image=image,
                level=level,
                note=note,
                emphasis=emphasis,
            )
        )

    suffix = Path(name).suffix.lower()
    if suffix == ".docx":
        _word(data, add)
    else:
        source = data.decode("utf-8-sig")
        if "\x00" in source or len(source) > 600_000:
            raise ValueError
        if suffix in (".md", ".markdown"):
            _markdown(source, add)
        elif suffix in (".htm", ".html") and re.search(r"<[a-zA-Z]", source):
            _html(source, add)
        else:
            raise ValueError
    if not blocks:
        raise ValueError
    return blocks
