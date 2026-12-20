"""Freeze only configured prose facts, then compare their actual published anchor ranges."""
from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path
from uuid import uuid4

from terminator.config.fact_references import EXPLICIT_FIELDS, FINDING_FIELDS, PROSE_SLOTS, parts
from terminator.render.finding_references import resolve_fact_fields
from terminator.render.prose_anchors import html_values, markdown_values, word_values
from terminator.render.renderers_core import _find_metric_result

_MAX_SLOTS = 48
_MAX_FIELDS = 24
_LITERAL = re.compile(r"[<>{}&|\[\]*_`\\\r\n\t\ue041\ue042]")
_BLOCK = re.compile(r"^\s*(?:[#>!]|[-+]\s|[0-9]+[.)]\s)")
_LABELS = {"text": "正文", "lead": "前导说明", "note": "表注", "tail": "段尾说明"}


@dataclass(frozen=True)
class BoundField:
    token: str
    value: str | None
    anchor: str = ""


@dataclass(frozen=True)
class PublishedProse:
    section_id: str
    section_title: str
    position: str
    slot: str
    label: str
    fields: tuple[BoundField, ...]
    targets: tuple[tuple[str, str], ...]

    def receipt(self, fmt, state, reason, path=None):
        return {"sectionId": self.section_id[:140], "sectionTitle": self.section_title[:240],
                "kind": "prose", "table": self.label[:140], "sheet": "", "format": fmt,
                "file": path.name[:200] if path else "", "status": state, "rows": len(self.fields), "reason": reason}


def _configured(config, lookup):
    from terminator.render.table_section import repeated_table_note, table_context_parts

    def one(block, position, nested=False):
        if not isinstance(block, dict) or block.get("ledger_only"):
            return
        metric = str(block.get("metric") or "")
        kind = block.get("type", "table")
        if kind == "evidence_paragraphs":
            from terminator.render.evidence_paragraphs import evaluate

            auxiliary = lookup(block["aux_evidence_metric"]) if block.get("aux_evidence_metric") else None
            for paragraph in evaluate(block, lookup(metric), auxiliary=auxiliary).paragraphs:
                suffix = {"lead": "段落导语", "tail": "段落收束"}.get(paragraph.slot.split(":")[-1],
                             f"逐项说明第 {paragraph.slot.split(':')[-1]} 段")
                yield position, paragraph.slot, suffix, paragraph.source, metric, nested, paragraph.data
            return
        if kind == "findings":
            for index, item in enumerate(block.get("items") or [], 1):
                if isinstance(item, dict):
                    yield position, f"finding:{index}", f"核心发现第 {index} 条", item.get("text"), str(item.get("metric") or metric), nested, None
        for slot in PROSE_SLOTS.get(kind, ()):
            source = block.get(slot)
            if slot == "note" and kind == "table" and isinstance(source, str) and repeated_table_note(
                source, table_context_parts(block, lookup(metric))
            ):
                continue
            label = "图注" if slot == "note" and kind == "chart" else _LABELS[slot]
            yield position, slot, label, source, "", nested, None

    for index, block in enumerate(config.get("blocks") or [], 1):
        if isinstance(block, dict) and block.get("ledger_only"):
            continue
        pos = f"第 {index} 块"
        if isinstance(block, dict) and block.get("type") == "row":
            children = [child for child in block.get("blocks") or [] if isinstance(child, dict)]
            for column, child in enumerate(children, 1):
                yield from one(child, f"{pos}第 {column} 列", True)
        else:
            yield from one(block, pos)
    if isinstance(legacy := config.get("findings"), dict):
        yield from one({**legacy, "type": "findings"}, "旧版发现")


def prepare_prose(profile, spec, formats, report):
    from terminator.render.table_section import _REF_RE
    from terminator.render.cross_ledger_route import SHEET_REF

    render = profile.get("render") or {}
    configured = (render.get("content_templates") or {}).get("sections") or {}
    nonce = uuid4().hex[:12]
    counter = 0
    plans, checks = [], []

    def lookup(metric):
        result = _find_metric_result(report, metric)
        return {} if result.get("_error") else result

    for chapter in spec.chapters:
        targets = tuple((fmt, item.key) for fmt, items in formats for item in items
                        if not item.chapter_id or item.chapter_id == chapter.id)
        for section in chapter.sections:
            config = configured.get(section.id)
            if section.renderer != "table_section" or not targets or not isinstance(config, dict):
                continue
            for pos, slot, label, source, default, nested, local in _configured(config, lookup):
                if not isinstance(source, str):
                    continue
                pattern = FINDING_FIELDS if slot.startswith(("finding:", "evidence:")) else EXPLICIT_FIELDS
                copy = SHEET_REF.sub(" ", _REF_RE.sub(" ", source))
                matches = [m for m in pattern.finditer(copy)
                           if parts(m)[1] != "text" and not (slot.startswith("evidence:") and parts(m)[1].startswith("human."))]
                if not matches:
                    continue
                name = f"{pos} · {label}"
                locator = PublishedProse(str(section.id), str(section.title), pos, slot, name, (), targets)
                if len(plans) + len(checks) >= _MAX_SLOTS:
                    checks.append(locator.receipt("binding", "manual", "超过正文绑定值核对上限，其余未自动核对"))
                    return plans, checks
                if nested or len(source) > 4000 or len(matches) > _MAX_FIELDS or _BLOCK.match(copy) or _LITERAL.search(pattern.sub("", copy)):
                    checks.append(locator.receipt("binding", "manual", "正文有复杂格式或其他占位符，未自动定位绑定值"))
                    continue
                fields = []
                for match in matches:
                    explicit, key, _ = parts(match)
                    if any(piece.startswith("_") for piece in key.split(".")):
                        resolved = {"text": "", "issues": [True]}
                    else:
                        resolved = resolve_fact_fields(match[0], pattern, lookup, default_metric=default,
                                                       default_data=local if local is not None else lookup(default),
                                                       display=render.get("number_display"))
                    value = resolved["text"]
                    if resolved["issues"] or not value or len(value) > 240 or _LITERAL.search(value):
                        fields.append(BoundField(match[0], None))
                        continue
                    counter += 1
                    fields.append(BoundField(match[0], value, f"DATF_{nonce}_{counter}"))
                plans.append(PublishedProse(locator.section_id, locator.section_title, pos, slot, name,
                                           tuple(fields), targets))
    return plans, checks


def read_prose(slot, fmt, path: Path | None, cache, max_bytes):
    def receipt(status, reason):
        return slot.receipt(fmt, status, reason, path)

    if path is None or not path.is_file():
        return receipt("mismatch", "未找到已配置的成品文件")
    try:
        if path.stat().st_size > max_bytes:
            return receipt("manual", "成品超出自动回读大小上限")
        key = ("prose-" + fmt, path)
        if key not in cache:
            cache[key] = {"markdown": markdown_values, "html": html_values, "docx": word_values}[fmt](path)
        actual = cache[key]
        prefix = next((field.anchor.rsplit("_", 1)[0] + "_" for field in slot.fields if field.anchor), "")
        if not prefix or not any(anchor.startswith(prefix) for anchor in actual):
            return receipt("manual", "成品没有本次可定位的绑定标记，或本段没有可读的值")
        for index, field in enumerate(slot.fields, 1):
            if field.anchor and actual.get(field.anchor) is None:
                return receipt("mismatch", f"第 {index} 个绑定值的实际位置缺失、重复或不完整")
            if field.anchor and actual[field.anchor] != field.value:
                return receipt("mismatch", f"第 {index} 个绑定值与生成前的指标不一致")
        if any(field.value is None for field in slot.fields):
            return receipt("manual", "已有位置的值相符，仍有未取到或不支持的绑定值")
        return receipt("verified", "成品中的绑定值相符；不核对句子的统计解释")
    except Exception:
        return receipt("manual", "无法可靠回读该成品，文件仍可下载")
