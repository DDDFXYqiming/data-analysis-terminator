from __future__ import annotations

from copy import copy
from pathlib import Path
from typing import Any

from terminator.logger import get_logger
from terminator.render.ledger_directory import DirectoryContext, SheetAudit, mark_columns, track_missing, write_directory
from terminator.render.markdown import _report_data_to_dict
from terminator.render.number_display import alert_color, display_link, excel_format, select_rule
from terminator.render.renderers_core import _find_metric_result
from terminator.render.table_rows import filter_rows, table_cell

logger = get_logger()


def _display_width(value: Any) -> int:
    text = str(value or "")
    return sum(2 if ord(char) > 127 else 1 for char in text)


def _cell(value: Any) -> Any:
    if value is None:
        return ""
    if isinstance(value, (int, float, str, bool)):
        return value
    return str(value)


def _resolve(rows: list[dict[str, Any]], columns: list[dict[str, Any]]) -> list[list[Any]]:
    table = []
    for row in rows:
        line = []
        for column in columns:
            key = str(column.get("key", ""))
            current: Any = row
            for part in key.split("."):
                current = current.get(part) if isinstance(current, dict) else None
            line.append(_cell(current))
        table.append(line)
    return table


def _sheet_from_block(data: dict[str, Any], block: dict[str, Any], audit: SheetAudit | None = None
                      ) -> tuple[list[str], list[list[Any]]]:
    rows_key = str(block.get("rows", "items"))
    if "row_filter" in block and block.get("nested"):
        raise ValueError("row_filter 仅支持普通工作表，不能与 nested 合用")
    selected = table_cell(data, rows_key)
    fallback = ""
    if "." in rows_key or "row_filter" in block and block.get("rows") is not None:
        rows = selected or []
    elif selected:
        rows = selected
    else:
        fallback = next((key for key in ("items", "rows") if data.get(key)), "")
        rows = data[fallback] if fallback else []
    if audit is not None:
        audit.source = fallback or rows_key
        if fallback and fallback != rows_key:
            audit.note(f"配置行集 {rows_key} {('不存在' if selected is None else '为空')}，沿用既有回退到 {fallback}")
        elif selected is None:
            audit.note(f"找不到配置行集 {rows_key}")
    if isinstance(rows, dict):
        rows = [{"key": key, "count": value} for key, value in rows.items()]
    if "row_filter" in block:
        rows = filter_rows(rows if isinstance(rows, list) else [], block["row_filter"])
    limit = int(block.get("limit", 500))
    rows = list(rows)
    if audit is not None:
        audit.limit_note = f"最多 {limit} 行" if limit >= 0 else "沿用已有行数限制"
        audit.available = sum(isinstance(row, dict) for row in rows)
    rows = rows[:limit]
    columns = block.get("columns") or []
    if not columns:
        keys: list[str] = []
        for row in rows:
            if isinstance(row, dict):
                for key in row:
                    if key not in keys:
                        keys.append(key)
        columns = [{"key": key, "label": key} for key in keys]
    header = [str(column.get("label", column.get("key", ""))) for column in columns]
    if audit is not None:
        mark_columns(rows, columns, audit, allow_lists="row_filter" in block)
    if "row_filter" in block:
        return header, [[_cell(table_cell(row, str(col.get("key", "")))) for col in columns] for row in rows]
    return header, _resolve([row for row in rows if isinstance(row, dict)], columns)


def _nested_sheet(data: dict[str, Any], block: dict[str, Any], audit: SheetAudit | None = None
                  ) -> tuple[list[str], list[list[Any]]]:
    if "row_filter" in block:
        raise ValueError("row_filter 仅支持普通工作表，不能与 nested 合用")
    nested_key = str(block.get("nested"))
    outer_key = str(block.get("rows", "items"))
    limit = int(block.get("outer_limit", 200))
    columns = block.get("columns") or []
    rows: list[dict[str, Any]] = []
    source = list(data.get(outer_key) or [])
    if audit is not None:
        audit.source = f"{outer_key} → {nested_key}"
        audit.limit_note = f"最多 {limit} 个外层分组"
        if len(source) > limit >= 0:
            audit.note(f"原有 {len(source)} 个外层分组，已按原规则截取")
        if outer_key not in data:
            audit.note(f"找不到配置行集 {outer_key}")
    for outer in source[:limit]:
        outer_count = outer.get("count")
        for sub in outer.get(nested_key) or []:
            rows.append({
                "key": outer.get("key"),
                "count": outer_count,
                "province": sub.get("key"),
                "province_count": sub.get("count"),
                "share_pct": round(sub.get("count", 0) / outer_count * 100, 2) if outer_count else 0,
            })
    header = [str(column.get("label", column.get("key", ""))) for column in columns]
    if audit is not None:
        mark_columns(rows, columns, audit)
    return header, _resolve(rows, columns)


def _section_sheets(profile_config: dict | None, *, include_section: bool = False) -> list[dict[str, Any]]:
    sections = ((profile_config or {}).get("content_templates") or {}).get("sections") or {}
    chapters = ((profile_config or {}).get("report") or {}).get("chapters") or []
    names = [str(item.get("id")) for chapter in chapters for item in (chapter.get("sections") or [])]
    names = [name for name in names if name in sections] or list(sections)
    blocks: list[dict[str, Any]] = []
    for name in names:
        section = sections.get(name) or {}
        for row in section.get("blocks") or []:
            if not isinstance(row, dict):
                continue
            for block in (row.get("blocks") or []) if row.get("type") == "row" else [row]:
                if isinstance(block, dict) and block.get("ledger_only") and block.get("ledger_sheet") and block.get("metric"):
                    block = {"count_label": (profile_config.get("content_templates") or {}).get("count_label", "数量"), **block}
                    if include_section:
                        block["_ledger_section"] = name
                    blocks.append(block)
    return blocks


def _flatten(data: dict[str, Any], block: dict[str, Any]) -> tuple[list[str], list[list[Any]]]:
    kind = str(block.get("type", "table"))
    sub_name = str(block.get("sub_name") or ("by_value"))
    if kind in ("pairs", "pairs_long"):
        outer_label = str(block.get("outer_label") or "分组")
        sub_label = str(block.get("sub_label") or "子项")
        rows = []
        for bucket in data.get("buckets") or []:
            total = int(bucket.get("doc_count") or 0) or 1
            for sub in (bucket.get(sub_name) or {}).get("buckets", []):
                count = int(sub.get("doc_count") or 0)
                rows.append([bucket.get("key", ""), sub.get("key", ""), count, round(count / total * 100, 2)])
        return [outer_label, sub_label, block.get("count_label", "数量"), "组内占比(%)"], rows
    if kind == "matrix":
        rows_key = str(block.get("rows", "items"))
        rows = []
        for item in data.get(rows_key) or []:
            for sub in item.get(sub_name) or []:
                rows.append([item.get("key", ""), sub.get("key", ""), int(sub.get("count") or 0)])
        return ["外层", "内层", block.get("count_label", "数量")], rows
    if kind == "ranked":
        key = str(block.get("rows", ""))
        source = data.get(key) if key else None
        source = source if source is not None else (data.get("items") or [])
        total = sum(int(row.get("count") or 0) for row in source) or 1
        return ["名称", block.get("count_label", "数量"), "占比(%)"], [
            [row.get("key", ""), int(row.get("count") or 0), round(int(row.get("count") or 0) / total * 100, 2)]
            for row in source
        ]
    return _sheet_from_block(data, block)


def _write_rows(sheet, header: list[str], rows: list[list[Any]], display, metric: str,
                columns: list[dict] | None = None) -> int:
    from openpyxl.comments import Comment

    sheet.append(header)
    header_index = sheet.max_row
    columns = columns or []
    rules = [select_rule(display, metric, columns[i] if i < len(columns) else {})[0] for i in range(len(header))]
    if not any(rules):
        for row in rows:
            sheet.append(row)
        return header_index
    for i, rule in enumerate(rules, 1):
        if not rule:
            continue
        notes = []
        if rule.get("compact"):
            notes.append("正文的万/亿是显示简写，此列保留原始单位和数值，未换算。")
        if rule.get("kind") == "ratio" and rule.get("symbol") is False:
            notes.append("比例保留原值；Excel 百分比显示需要百分号。")
        if rule.get("missing") not in (None, ""):
            notes.append("无值单元格在 Excel 中仍留空，不写入替代文字。")
        if rule.get("max_chars") or rule.get("kind") == "date":
            notes.append("保留原始文本与类型，不将字符串改成日期或截断存值。")
        if notes:
            sheet.cell(header_index, i).comment = Comment("\n".join(notes), "DAT 显示格式")
    for row in rows:
        sheet.append(row)
        index = sheet.max_row
        for i, (value, rule) in enumerate(zip(row, rules), 1):
            if not rule:
                continue
            cell = sheet.cell(index, i)
            old = columns[i-1].get("format") if i <= len(columns) else None
            native = excel_format(value, rule, old)
            if native:
                cell.number_format = native
            link = display_link(value, rule)
            if link:
                cell.hyperlink = link
                cell.style = "Hyperlink"
            if alert_color(value, rule):
                font = copy(cell.font)
                font.color = "FFC00000"
                cell.font = font
    return header_index


def _write_sheet(workbook, title: str, header: list[str], rows: list[list[Any]], display=None, metric: str = "",
                 columns: list[dict] | None = None):
    sheet = workbook.create_sheet(title=title)
    _write_rows(sheet, header, rows, display, metric, columns)
    for index, column in enumerate(header, 1):
        body = [_display_width(row[index - 1]) for row in rows if index - 1 < len(row)]
        body.sort()
        peak = body[min(len(body) - 1, int(len(body) * 0.9))] if body else 0
        width = max(_display_width(column) * 1.2, peak + 3, 10)
        sheet.column_dimensions[sheet.cell(row=1, column=index).column_letter].width = min(width, 58)
    sheet.freeze_panes = "A2"
    return sheet


def preview_sheet(data: dict[str, Any], block: dict[str, Any]) -> tuple[list[str], list[list[Any]]]:
    return _sheet_from_block(data, block)


def render_ledger(report_data, profile_config: dict | None, out_path: Path,
                  *, full_profile: dict | None = None) -> Path | None:
    config = (profile_config or {}).get("ledgers") or {}
    display = (profile_config or {}).get("number_display")
    data_dict = _report_data_to_dict(report_data)
    from openpyxl import Workbook

    workbook = Workbook()
    workbook.remove(workbook.active)
    has_directory = (profile_config or {}).get("ledger_directory") is True
    entries: list[SheetAudit] = []

    def audit_for(requested, metric, block):
        if not has_directory:
            return None
        item = SheetAudit(str(requested), str(metric), block.get("_ledger_section"),
                          str(block.get("rows") or ""), "row_filter" in block)
        entries.append(item)
        return item

    def recorded(audit, sheet, rows, header_row=1):
        if audit is not None:
            audit.worksheet, audit.written, audit.header_row = sheet.title, len(rows), header_row
            if not rows and not audit.notes:
                audit.note("所选口径没有数据行")

    written = 0
    for name, spec in config.items():
        metric_id = spec["metric"]
        data = _find_metric_result(data_dict, metric_id)
        if not data:
            raise ValueError(f"Ledger {name} is missing metric result {metric_id}")
        for block in spec.get("sheets", []):
            requested = str(block.get("sheet_name") or block.get("title") or name)
            audit = audit_for(requested, metric_id, block)
            if audit is not None:
                track_missing(data, audit)
            if block.get("nested"):
                header, rows = _nested_sheet(data, block, audit)
            else:
                header, rows = _sheet_from_block(data, block, audit)
            if not header:
                if audit is not None:
                    audit.note("没有可写出的表头")
                continue
            sheet = _write_sheet(workbook, requested[:31], header, rows, display, metric_id,
                                 None if block.get("nested") else block.get("columns"))
            recorded(audit, sheet, rows)
            written += 1
    for block in _section_sheets(profile_config, include_section=has_directory):
        metric_id = str(block["metric"])
        requested = str(block.get("ledger_sheet"))
        audit = audit_for(requested, metric_id, block)
        data = _find_metric_result(data_dict, metric_id)
        columns = None
        routed = block.get("type") == "table" and block.get("ledger_append")
        if not data:
            if routed:
                raise ValueError(f"台账表格缺少指标结果：{block['metric']}")
            if audit is not None:
                audit.note("缺少指标结果")
            continue
        if audit is not None:
            track_missing(data, audit)
        if routed:
            from terminator.render.table_section import display_table
            source, columns, visible, _, _ = display_table(data, block)
            if audit is not None:
                audit.source = str(source)
                audit.limit_note = "沿用正文表格展示范围"
                if table_cell(data, str(source)) is None:
                    audit.note("配置行集缺失；正文兼容逻辑可能使用其他结果")
            if block.get("province_column"):
                from terminator.render.table_provinces import append_column, with_lookup

                data = with_lookup(data, block, _find_metric_result(data_dict, block["province_column"]["metric"]))
                columns, visible = append_column(columns, visible, block, data)
            header = [str(c.get("label") or c["key"]) for c in columns]
            rows = [[_cell(table_cell(row, c["key"])) for c in columns] for row in visible]
            if audit is not None:
                mark_columns(visible, columns, audit, allow_lists=True)
        elif block.get("nested"):
            header, rows = _nested_sheet(data, block, audit)
        elif block.get("type") in ("pairs", "pairs_long", "matrix", "ranked"):
            header, rows = _flatten(data, block)
            if audit is not None:
                audit.source = "buckets" if block.get("type") in ("pairs", "pairs_long") else str(block.get("rows") or "items")
                audit.limit_note = "按现有报表结构展开"
        else:
            header, rows = _sheet_from_block(data, block, audit)
        if not header:
            if audit is not None:
                audit.note("没有可写出的表头")
            continue
        title = requested[:31]
        if title in workbook.sheetnames:
            if routed:
                sheet = workbook[title]
                sheet.append([])
                header_row = _write_rows(sheet, header, rows, display, metric_id, columns)
                recorded(audit, sheet, rows, header_row)
            elif audit is not None:
                audit.note("工作表重名；沿用旧规则跳过这个数据段")
            continue
        sheet = _write_sheet(workbook, title, header, rows, display, metric_id, columns)
        recorded(audit, sheet, rows)
        written += 1
    if entries:
        write_directory(workbook, entries, DirectoryContext.build(full_profile, data_dict, profile_config or {}))
    if not written and not entries:
        return None
    out_path.parent.mkdir(parents=True, exist_ok=True)
    workbook.save(out_path)
    return out_path


def render_all_ledger(report_data, out_dir: Path, profile_path: str | None = None) -> dict[str, Path]:
    from terminator.config.profile import load_profile

    profile = load_profile(profile_path)
    config = profile.get("render") or {}
    ledgers = config.get("ledgers") or {}
    if not ledgers and not _section_sheets(config):
        return {}
    filename = str(config.get("ledger_filename") or "分析台账.xlsx")
    path = render_ledger(report_data, config, out_dir / filename, full_profile=profile)
    if not path:
        return {}
    logger.info("Written: %s" % path)
    return {"ledger": path}
