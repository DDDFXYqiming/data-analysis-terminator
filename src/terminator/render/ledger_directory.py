"""Build the optional catalog from worksheet writes, not from trial previews."""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field
from difflib import get_close_matches
import re
from typing import Any

from terminator.config.profile import report_spec_from_profile


@dataclass(frozen=True)
class BusinessSheet:
    group: str = ""
    order: int | None = None
    note: str = ""
    hidden: bool = False


def business_sheet(block):
    raw = block.get("business_directory")
    if raw is None:
        return BusinessSheet()
    if not isinstance(raw, dict) or raw.keys() - {"group", "order", "note", "hidden"}:
        raise ValueError("业务目录配置无效")
    group, note = raw.get("group", ""), raw.get("note", "")
    order, hidden = raw.get("order"), raw.get("hidden", False)
    if (not isinstance(group, str) or len(group) > 100 or not isinstance(note, str) or len(note) > 240
            or order is not None and (type(order) is not int or not 1 <= order <= 1000)
            or type(hidden) is not bool):
        raise ValueError("业务目录顺序应为 1–1000；章节和说明请使用普通文本")
    return BusinessSheet(group.strip(), order, note.strip(), hidden)


def worksheet_intro(block, routed=()):
    value = block.get("worksheet_intro")
    if value is None:
        return ()
    if (not isinstance(value, dict) or set(value) - {"title", "notes"}
            or not isinstance(value.get("title", ""), str) or len(value.get("title", "")) > 120
            or not isinstance(value.get("notes", []), list) or len(value.get("notes", [])) > 2
            or any(not isinstance(line, str) or len(line) > 240 for line in value.get("notes", []))):
        raise ValueError("工作表标题限 120 字，表头前最多两行各 240 字说明")
    lines = tuple(v.strip() for v in (value.get("title", ""), *value.get("notes", [])) if v.strip())
    if any(not line.isprintable() for line in lines):
        raise ValueError("工作表标题或说明请使用单行普通文字")
    if lines and (block.get("nested") or block.get("table_display") or "compose" in block
                  or "group_by" in block or str(block.get("sheet_name", ""))[:31].casefold() in routed):
        raise ValueError("表头前标题说明只支持未用于正文追加的普通独立工作表")
    return lines


@dataclass
class SheetAudit:
    requested: str
    metric: str
    section: str | None = None
    source: str = ""
    filter_used: bool = False
    limit_note: str = ""
    available: int | None = None
    written: int = 0
    total_written: int | None = None
    worksheet: str = ""
    header_row: int = 1
    notes: list[str] = field(default_factory=list)
    returned: int | None = None
    remaining: int | None = None
    upstream: str | None = None
    implicit_limit: bool = False
    can_expand: bool = False
    column_checks: list[dict] = field(default_factory=list)
    column_notes: list[str] = field(default_factory=list)
    preview: bool = False
    column_error: str = ""
    business: BusinessSheet = field(default_factory=BusinessSheet)

    def note(self, text: str) -> None:
        if text not in self.notes:
            self.notes.append(text)


def _report_period(data, config):
    raw = str(data.get("report_focus_month") or (config.get("data") or {}).get("target_month") or "")
    if month := re.fullmatch(r"(\d{4})-?(0[1-9]|1[0-2])", raw):
        return f"{month[1]}-{month[2]}（报告目标月）"
    dates = data.get("date_range")
    if isinstance(dates, (list, tuple)) and len(dates) == 2 and all(re.fullmatch(r"\d{4}-\d{2}-\d{2}", str(d)[:10]) for d in dates):
        return f"{str(dates[0])[:10]} 至 {str(dates[1])[:10]}（报告显示范围）"
    return ""


@dataclass
class DirectoryContext:
    period: str
    metrics: dict[str, dict]
    sections: dict[str, str]
    references: dict[str, set[str]]

    @classmethod
    def build(cls, profile: dict | None, report_data: dict, render: dict):
        cfg = profile or {}
        definitions = {m["id"]: m for m in (cfg.get("metrics") or {}).get("metrics", ()) if isinstance(m, dict) and m.get("id")}
        model = report_spec_from_profile(cfg) if cfg.get("report") else None
        sections = {s.id: s.title for c in model.chapters for s in c.sections} if model else {}
        references = defaultdict(set)
        for chapter in model.chapters if model else ():
            for section in chapter.sections:
                for metric in section.metrics:
                    references[metric].add(section.id)
        templates = (render.get("content_templates") or {}).get("sections") or {}
        for sid, section in templates.items():
            if not isinstance(section, dict):
                continue
            for row in section.get("blocks") or ():
                if not isinstance(row, dict):
                    continue
                for block in (row.get("blocks") or ()) if row.get("type") == "row" else (row,):
                    if (isinstance(block, dict) and not block.get("ledger_only")
                            and isinstance(block.get("metric"), str) and block["metric"]):
                        references[block["metric"]].add(sid)
        return cls(_report_period(report_data, cfg), definitions, sections, references)

    def describe(self, audit: SheetAudit) -> tuple[str, str]:
        definition = self.metrics.get(audit.metric)
        if definition is None:
            scope = "未取得指标范围声明"
        elif definition.get("scope") == "all":
            scope = "指标配置：全范围"
        elif definition.get("period") or definition.get("start_date") or definition.get("end_date"):
            scope = "指标另设统计区间"
        else:
            scope = "按指标及方案范围"
        filters = ("base_filter", "filters", "filter", "exclude", "row_filters", "where")
        if definition and any(definition.get(key) for key in filters):
            scope += "；指标另有筛选"
        if audit.filter_used:
            scope += "；工作表单独筛选"
        if audit.limit_note:
            scope += "；" + audit.limit_note
        related = self.references.get(audit.metric, set()) if audit.section is None else {audit.section}
        ordered = [self.sections[sid] for sid in self.sections if sid in related]
        ordered.extend(sorted(related - self.sections.keys()))
        return scope, "；".join(ordered) or "独立台账"


def track_missing(data: dict, audit: SheetAudit) -> None:
    if data.get("_error") or data.get("status") in ("failed", "error", "incomplete", "missing_source"):
        audit.note("指标结果失败、缺失或不完整")
    if data.get("truncated") is True or data.get("complete") is False or data.get("approximate") is True:
        audit.note("上游结果有限制或为近似，不代表全量")


def mark_columns(rows: list[Any], columns: list[dict], audit: SheetAudit, *, allow_lists=False) -> None:
    def has_path(row, path):
        for token in path.split("."):
            if isinstance(row, dict) and token in row:
                row = row[token]
            elif allow_lists and isinstance(row, list) and token.isascii() and token.isdigit() and len(token) < 9 and int(token) < len(row):
                row = row[int(token)]
            else:
                return False
        return True

    if rows and columns:
        missing = [str(c.get("key") or "") for c in columns
                   if c.get("key") and not any(has_path(row, str(c["key"])) for row in rows)]
        if missing:
            audit.note("已写入部分找不到列：" + "、".join(missing[:8]) +
                       (f"（另有 {len(missing) - 8} 列）" if len(missing) > 8 else ""))


_ABSENT = object()


def inspect_columns(rows, columns, audit: SheetAudit, *, allow_lists: bool, enforce: bool,
                    exported: int, source_rows: list[dict]) -> None:
    """Check keys against the selected result rows, before the workbook limit."""
    if not rows or not columns:
        return
    from terminator.render.table_rows import path_value

    def lookup(row, key):
        if allow_lists:
            return row[key] if key in row else path_value(row, key, _ABSENT)
        cell = row
        for part in key.split("."):
            cell = cell.get(part, _ABSENT) if isinstance(cell, dict) else _ABSENT
            if cell is _ABSENT:
                break
        return cell

    key_fields = None
    problems = []
    for index, column in enumerate(columns, 1):
        if not (key := str(column.get("key") or "")):
            continue
        absent, nulls, zeros, absent_written = 0, 0, 0, 0
        for i, row in enumerate(rows):
            cell = lookup(row, key)
            if cell is _ABSENT:
                absent += 1
                absent_written += i < exported
            elif cell is None:
                nulls += 1
            elif not isinstance(cell, bool) and isinstance(cell, (int, float)) and cell == 0:
                zeros += 1
        in_filtered_out = absent == len(rows) and source_rows is not rows and any(
            lookup(row, key) is not _ABSENT for row in source_rows
        )
        state = ("missing" if absent == len(rows) and not in_filtered_out else "partial" if absent else
                 "all_null" if nulls == len(rows) else "present")
        if state == "present" and not zeros:
            continue
        label = str(column.get("label") or key)
        candidates = []
        if state == "missing":
            if key_fields is None:
                key_fields = sorted({k for row in source_rows for k in row if isinstance(k, str)})
            candidates = get_close_matches(key, key_fields, n=5, cutoff=.35)
            candidates += [candidate for candidate in key_fields if candidate not in candidates][:5 - len(candidates)]
        info = {"column": index, "label": label, "key": key, "status": state,
                "missing": absent, "nulls": nulls, "zeros": zeros, "candidates": candidates}
        audit.column_checks.append(info)
        prefix = f"第 {index} 列「{label}」({key})"
        if state == "missing":
            message = prefix + "：所选非空行集完全找不到此键"
            if candidates:
                message += "；候选字段（请确认统计口径）：" + "、".join(candidates)
            if enforce:
                problems.append(message)
        elif state == "partial":
            message = f"{prefix}：{absent}/{len(rows)} 行缺键，{nulls} 行为明确空值，{zeros} 行为数值零"
            if exported and absent_written == exported:
                message += "；当前写入范围内全缺键"
        elif state == "all_null":
            message = f"{prefix}：键存在，{nulls} 行均为明确空值"
        else:
            message = f"{prefix}：保留 {zeros} 个数值零"
        audit.column_notes.append(message)
    if problems:
        audit.column_error = (f"工作表「{audit.requested}」 / 指标「{audit.metric}」 / 行集「{audit.source}」："
                              + "；".join(problems))
        if not audit.preview:
            raise ValueError(audit.column_error)


UPSTREAM_LABELS = {"limited": "上游只返部分/近似；不是业务全量",
                   "declared": "源指标声明完整，仍受统计口径限制",
                   "unknown": "上游覆盖未知；不能宣称业务全量"}


def write_directory(workbook, visible_entries: list[SheetAudit], context: DirectoryContext) -> None:
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.utils.cell import get_column_letter, quote_sheetname
    from openpyxl.worksheet.hyperlink import Hyperlink

    # Keep the exact names and order of already-created business worksheets.
    business_order = {name: i for i, name in enumerate(workbook.sheetnames)}
    directory = workbook.create_sheet("目录", 0)
    headers = ["打开工作表", "配置名称", "指标", "行集", "报告账期", "导出范围",
               "写入数据行（本页）", "筛选后可用行", "关联章节", "缺项与备注",
               "上游返回行", "实际写入（逻辑表合计）", "筛选后未写入行", "上游覆盖"]
    directory.append(headers)
    for cell in directory[1]:
        cell.font = Font(bold=True, color="FFFFFF")
        cell.fill = PatternFill("solid", fgColor="26445A")
    for audit in sorted(visible_entries, key=lambda x: (business_order.get(x.worksheet, len(business_order)), x.header_row)):
        scope, sections = context.describe(audit)
        notes = [*audit.notes, *audit.column_notes]
        if audit.worksheet and audit.worksheet != audit.requested:
            notes.append("实际表名与配置名不同")
        written = audit.written if audit.total_written is None else audit.total_written
        if audit.available is not None and written < audit.available:
            notes.append("未写入全部可用行")
        if audit.business.hidden:
            notes.append("已隐藏中间工作表；不影响同工作簿的公式引用")
        row = [
            audit.worksheet or "未写入", audit.requested, audit.metric, audit.source or "未记录",
            context.period or "未确定", scope, audit.written, audit.available,
            sections, "；".join(notes)[:32_000] or "—",
            audit.returned, written, audit.remaining, UPSTREAM_LABELS.get(audit.upstream),
        ]
        directory.append(row)
        for cell, value in zip(directory[directory.max_row], row, strict=True):
            if isinstance(value, str):
                cell.data_type = "s"
            cell.alignment = Alignment(vertical="top", wrap_text=True)
        if audit.worksheet and not audit.business.hidden:
            link = directory.cell(directory.max_row, 1)
            link.hyperlink = Hyperlink(ref=link.coordinate,
                                       location=f"{quote_sheetname(audit.worksheet)}!A{audit.header_row}",
                                       display=audit.worksheet)
            link.style = "Hyperlink"
    for i, width in enumerate((24, 24, 21, 22, 18, 35, 17, 17, 28, 56, 17, 22, 22, 40), 1):
        directory.column_dimensions[get_column_letter(i)].width = width
    directory.freeze_panes = "B2"
    directory.auto_filter.ref = directory.dimensions
    workbook.active = 0


def write_business_directory(workbook, entries, context):
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.worksheet.hyperlink import Hyperlink
    from openpyxl.utils.cell import quote_sheetname
    from terminator.render.ledger_rows import write_excel_row

    physical = {title: index for index, title in enumerate(workbook.sheetnames)}
    chapters = {section: index for index, section in enumerate(context.sections)}

    def order(audit):
        _, associated = context.describe(audit)
        rank = chapters.get(audit.section, len(chapters))
        if audit.section is None and audit.metric in context.references:
            rank = min((chapters.get(s, rank) for s in context.references[audit.metric]), default=rank)
        return (audit.business.order or 1001 + rank, physical.get(audit.worksheet, len(physical)),
                audit.header_row, associated)

    sheet = workbook.create_sheet("业务目录", 0)
    write_excel_row(sheet, 1, ["章节与工作表", "数据行", "统计口径与使用提示"])
    for cell in sheet[1]:
        cell.font = Font(bold=True, color="FFFFFF")
        cell.fill = PatternFill("solid", fgColor="26445A")
    for audit in sorted(entries, key=order):
        if audit.business.hidden:
            if audit.worksheet:
                workbook[audit.worksheet].sheet_state = "hidden"
            continue
        scope, section = context.describe(audit)
        page = audit.worksheet or audit.requested
        heading = f"{audit.business.group or section} · {page}"
        notes = [audit.business.note, scope, *audit.notes, *audit.column_notes]
        index = sheet.max_row + 1
        write_excel_row(sheet, index, [heading, audit.written if audit.worksheet else None,
                                        "；".join(v for v in notes if v)[:32_000]])
        if audit.worksheet:
            cell = sheet.cell(index, 1)
            cell.hyperlink = Hyperlink(ref=cell.coordinate, location=f"{quote_sheetname(audit.worksheet)}!A{audit.header_row}",
                                       display=heading)
            cell.style = "Hyperlink"
        for cell in sheet[index]:
            cell.alignment = Alignment(wrap_text=True, vertical="top")
    sheet.column_dimensions["A"].width = 41
    sheet.column_dimensions["B"].width = 11
    sheet.column_dimensions["C"].width = 65
    sheet.freeze_panes = "A2"
    sheet.auto_filter.ref = sheet.dimensions
    workbook.active = 0
