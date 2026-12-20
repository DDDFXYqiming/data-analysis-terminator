"""Private build markers and native, non-visible anchors for published fact values."""
from __future__ import annotations

import re
from collections import defaultdict
from contextlib import contextmanager
from contextvars import ContextVar

_ACTIVE = ContextVar("bound_prose_anchors", default=None)
_ID = r"DATF_[0-9a-f]{12}_[0-9]{1,4}"
_BUILD = re.compile(r"\ue041([SE])(" + _ID + r")\ue042")
_OPEN = re.compile(r'<span data-dat-fact="(' + _ID + r')">')
_CLOSE = re.compile(r"<!--DAT:E:(" + _ID + r")-->")


@contextmanager
def publishing(slots):
    by_position = {(slot.section_id, slot.position, slot.slot): slot for slot in slots}
    ids = {field.anchor for slot in slots for field in slot.fields if field.anchor}
    token = _ACTIVE.set((by_position, ids))
    try:
        yield
    finally:
        _ACTIVE.reset(token)


def binder(section, position, slot, numbering=None):
    active = _ACTIVE.get()
    if active is None or section is None or getattr(numbering, "collect_only", False):
        return None
    selected = active[0].get((str(section.id), position, slot))
    if selected is None:
        return None
    queues = defaultdict(list)
    for field in selected.fields:
        queues[field.token].append(field.anchor)
    cursors = defaultdict(int)

    def wrap(token, shown):
        index = cursors[token]
        cursors[token] += 1
        ids = queues[token]
        if index < len(ids) and (anchor := ids[index]):
            return f"\ue041S{anchor}\ue042{shown}\ue041E{anchor}\ue042"
        return shown
    return wrap


def finish_text(text):
    active = _ACTIVE.get()
    if active is None or not active[1]:
        return text

    def replace(match):
        phase, anchor = match.groups()
        if anchor not in active[1]:
            return match[0]
        # A leading HTML comment would be parsed as a block in Markdown.
        # A span around non-empty inline text has the same carrier in both formats.
        return f'<span data-dat-fact="{anchor}">' if phase == "S" else f"</span><!--DAT:E:{anchor}-->"
    return _BUILD.sub(replace, text)


def finish_word(doc):
    active = _ACTIVE.get()
    if active is None or not active[1]:
        return
    from copy import deepcopy
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn

    start, stop = qn("w:bookmarkStart"), qn("w:bookmarkEnd")
    text, properties = qn("w:t"), qn("w:rPr")
    xml_space = "{http://www.w3.org/XML/1998/namespace}space"
    existing = [int(value) for entry in doc.element.body.iter(start, stop)
                if (value := entry.get(qn("w:id"), "")).isdigit()]
    serial = max(existing, default=-1) + 1
    ids = {}
    for run in list(doc.element.body.xpath(".//w:p/w:r[w:t]")):
        if not any(_BUILD.search(node.text or "") for node in run if node.tag == text):
            continue
        rebuilt = []

        def new_run():
            copy = OxmlElement("w:r")
            copy.attrib.update(run.attrib)
            if (style := run.find(properties)) is not None:
                copy.append(deepcopy(style))
            return copy

        current = new_run()
        for child in run:
            if child.tag == properties:
                continue
            if child.tag != text:
                current.append(deepcopy(child))
                continue
            value = child.text or ""
            cursor = 0
            for match in _BUILD.finditer(value):
                phase, anchor = match.groups()
                if anchor not in active[1]:
                    continue
                if cursor < match.start():
                    node = OxmlElement("w:t")
                    node.set(xml_space, "preserve")
                    node.text = value[cursor:match.start()]
                    current.append(node)
                if any(node.tag != properties for node in current):
                    rebuilt.append(current)
                current = new_run()
                if anchor not in ids:
                    ids[anchor] = str(serial)
                    serial += 1
                bookmark = OxmlElement("w:bookmarkStart" if phase == "S" else "w:bookmarkEnd")
                bookmark.set(qn("w:id"), ids[anchor])
                if phase == "S":
                    bookmark.set(qn("w:name"), anchor)
                rebuilt.append(bookmark)
                cursor = match.end()
            if cursor < len(value):
                node = OxmlElement("w:t")
                node.set(xml_space, "preserve")
                node.text = value[cursor:]
                current.append(node)
        if any(node.tag != properties for node in current):
            rebuilt.append(current)
        for node in rebuilt:
            run.addprevious(node)
        run.getparent().remove(run)


def _parse_events(events):
    """An anchor must enclose one plain value, uniquely and in the same paragraph."""
    hits = {}
    opened = None
    for phase, value in events:
        if phase == "S":
            if opened is not None:
                hits[opened] = hits[value] = None
                opened = None
                continue
            if value in hits:
                hits[value] = None
                opened = None
            else:
                opened = value
                hits[value] = ""
        elif phase == "E":
            if opened != value or opened is None:
                hits[value] = None
                if opened is not None:
                    hits[opened] = None
            opened = None
        elif opened is not None:
            if phase != "text" or hits[opened] is None or len(hits[opened]) + len(value) > 480:
                hits[opened] = None
            else:
                hits[opened] += value
    if opened is not None:
        hits[opened] = None
    return hits


def _combine(mapping, found):
    for key, value in found.items():
        mapping[key] = None if key in mapping else value


def markdown_values(path):
    from markdown_it import MarkdownIt

    result = {}
    tokens = MarkdownIt("commonmark", {"html": True}).enable("table").parse(path.read_text(encoding="utf-8"))
    for token in tokens:
        if token.type != "inline":
            continue
        events = []
        children = token.children or ()
        index = 0
        while index < len(children):
            child = children[index]
            if child.type == "html_inline" and (opening := _OPEN.fullmatch(child.content)):
                events.append(("S", opening[1]))
            elif (child.type == "html_inline" and child.content == "</span>" and index+1 < len(children)
                  and children[index+1].type == "html_inline" and (closing := _CLOSE.fullmatch(children[index+1].content))):
                events.append(("E", closing[1]))
                index += 1
            elif child.type == "html_inline" and (dangling := _CLOSE.fullmatch(child.content)):
                # A repeated or orphaned marker is ambiguous even if the first pair matched.
                events.append(("unsupported", ""))
                events.append(("E", dangling[1]))
            else:
                events.append(("text" if child.type == "text" else "unsupported", child.content))
            index += 1
        _combine(result, _parse_events(events))
    return result


def html_values(path):
    from lxml import etree, html

    root = html.fromstring(path.read_bytes())
    result = {}
    for span in root.xpath("//span[@data-dat-fact]"):
        anchor = span.get("data-dat-fact")
        if not re.fullmatch(_ID, anchor):
            continue
        end = span.getnext()
        valid = (isinstance(end, etree._Comment) and end.text == f"DAT:E:{anchor}"
                 and not len(span) and not span.tail and not span.xpath(
                     "./ancestor-or-self::*[@hidden or @aria-hidden='true' or self::code or self::pre]")
                 and not any(re.search(r"display:none|visibility:hidden",
                                        re.sub(r"\s+", "", n.get("style", "")).lower())
                         for n in [span, *span.iterancestors()]))
        _combine(result, {anchor: (span.text or "") if valid else None})
    # A duplicate end, even on a different node, makes the marker ambiguous.
    endings = defaultdict(int)
    for comment in root.xpath("//comment()"):
        found = re.fullmatch(r"DAT:E:(" + _ID + r")", comment.text or "")
        if found:
            endings[found[1]] += 1
    return {key: value if endings[key] == 1 else None for key, value in result.items()}


def word_values(path):
    from docx import Document
    from docx.oxml.ns import qn

    root = Document(path).element.body
    start, end, text = qn("w:bookmarkStart"), qn("w:bookmarkEnd"), qn("w:t")
    id_attr, name_attr = qn("w:id"), qn("w:name")
    keys = defaultdict(list)
    repeats = defaultdict(int)
    result = {}
    for mark in root.iter(start, end):
        ident = mark.get(id_attr)
        if mark.tag == end:
            repeats[ident] += 1
        else:
            keys[ident].append(mark.get(name_attr, ""))
    for paragraph in root.xpath(".//w:p[./w:bookmarkStart or ./w:bookmarkEnd]"):
        events = []
        for child in paragraph:
            if child.tag in (start, end):
                ident = child.get(id_attr)
                group = keys[ident]
                if len(group) == 1 and repeats[ident] == 1 and re.fullmatch(_ID, group[0]):
                    events.append(("S" if child.tag == start else "E", group[0]))
                else:
                    for name in group:
                        if re.fullmatch(_ID, name):
                            result[name] = None
                    events.append(("unsupported", ""))
            elif child.tag == qn("w:r") and not child.xpath("./w:rPr/w:vanish|./w:rPr/w:webHidden"):
                events.append(("text", "".join(node.text or "" for node in child if node.tag == text)))
                if any(node.tag not in (text, qn("w:rPr")) for node in child):
                    events.append(("unsupported", ""))
            else:
                events.append(("unsupported", ""))
        _combine(result, _parse_events(events))
    return result
