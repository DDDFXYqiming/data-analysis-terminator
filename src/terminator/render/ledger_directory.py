"""Build the optional catalog from worksheet writes, not from trial previews."""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field
import re
from typing import Any

from terminator.config.profile import report_spec_from_profile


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


def write_directory(workbook, visible_entries: list[SheetAudit], context: DirectoryContext) -> None:
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.utils.cell import get_column_letter, quote_sheetname
    from openpyxl.worksheet.hyperlink import Hyperlink

    # Keep the exact names and order of already-created business worksheets.
    business_order = {name: i for i, name in enumerate(workbook.sheetnames)}
    directory = workbook.create_sheet("目录", 0)
    headers = ["打开工作表", "配置名称", "指标", "行集", "报告账期", "导出范围",
               "写入数据行", "结果内可用行", "关联章节", "缺项与备注"]
    directory.append(headers)
    for cell in directory[1]:
        cell.font = Font(bold=True, color="FFFFFF")
        cell.fill = PatternFill("solid", fgColor="26445A")
    for audit in sorted(visible_entries, key=lambda x: (business_order.get(x.worksheet, len(business_order)), x.header_row)):
        scope, sections = context.describe(audit)
        notes = list(audit.notes)
        if audit.worksheet and audit.worksheet != audit.requested:
            notes.append("实际表名与配置名不同")
        written = audit.written if audit.total_written is None else audit.total_written
        if audit.available is not None and written < audit.available:
            notes.append("未写入全部可用行")
        row = [
            audit.worksheet or "未写入", audit.requested, audit.metric, audit.source or "未记录",
            context.period or "未确定", scope, audit.written, audit.available,
            sections, "；".join(notes) or "—",
        ]
        directory.append(row)
        for cell, value in zip(directory[directory.max_row], row, strict=True):
            if isinstance(value, str):
                cell.data_type = "s"
            cell.alignment = Alignment(vertical="top", wrap_text=True)
        if audit.worksheet:
            link = directory.cell(directory.max_row, 1)
            link.hyperlink = Hyperlink(ref=link.coordinate,
                                       location=f"{quote_sheetname(audit.worksheet)}!A{audit.header_row}",
                                       display=audit.worksheet)
            link.style = "Hyperlink"
    for i, width in enumerate((24, 24, 21, 22, 18, 35, 13, 13, 28, 44), 1):
        directory.column_dimensions[get_column_letter(i)].width = width
    directory.freeze_panes = "B2"
    directory.auto_filter.ref = directory.dimensions
    workbook.active = 0
