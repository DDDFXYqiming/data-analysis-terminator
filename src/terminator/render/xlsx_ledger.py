from __future__ import annotations

from copy import copy
from pathlib import Path
from typing import Any

from terminator.logger import get_logger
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


def _sheet_from_block(data: dict[str, Any], block: dict[str, Any]) -> tuple[list[str], list[list[Any]]]:
    rows_key = str(block.get("rows", "items"))
    if "row_filter" in block and block.get("nested"):
        raise ValueError("row_filter 仅支持普通工作表，不能与 nested 合用")
    if "row_filter" in block and block.get("rows") is not None:
        rows = table_cell(data, rows_key) or []
    else:
        selected = table_cell(data, rows_key)
        rows = (selected or []) if "." in rows_key else selected or data.get("items") or data.get("rows") or []
    if isinstance(rows, dict):
        rows = [{"key": key, "count": value} for key, value in rows.items()]
    if "row_filter" in block:
        rows = filter_rows(rows if isinstance(rows, list) else [], block["row_filter"])
    limit = int(block.get("limit", 500))
    rows = list(rows)[:limit]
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
    if "row_filter" in block:
        return header, [[_cell(table_cell(row, str(col.get("key", "")))) for col in columns] for row in rows]
    return header, _resolve([row for row in rows if isinstance(row, dict)], columns)


def _nested_sheet(data: dict[str, Any], block: dict[str, Any]) -> tuple[list[str], list[list[Any]]]:
    if "row_filter" in block:
        raise ValueError("row_filter 仅支持普通工作表，不能与 nested 合用")
    nested_key = str(block.get("nested"))
    outer_key = str(block.get("rows", "items"))
    limit = int(block.get("outer_limit", 200))
    columns = block.get("columns") or []
    rows: list[dict[str, Any]] = []
    for outer in list(data.get(outer_key) or [])[:limit]:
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
    return header, _resolve(rows, columns)


def _section_sheets(profile_config: dict | None) -> list[dict[str, Any]]:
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
                    blocks.append({"count_label": (profile_config.get("content_templates") or {}).get("count_label", "数量"), **block})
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
                columns: list[dict] | None = None) -> None:
    from openpyxl.comments import Comment

    sheet.append(header)
    header_index = sheet.max_row
    columns = columns or []
    rules = [select_rule(display, metric, columns[i] if i < len(columns) else {})[0] for i in range(len(header))]
    if not any(rules):
        for row in rows:
            sheet.append(row)
        return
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


def _write_sheet(workbook, title: str, header: list[str], rows: list[list[Any]], display=None, metric: str = "",
                 columns: list[dict] | None = None) -> None:
    sheet = workbook.create_sheet(title=title)
    _write_rows(sheet, header, rows, display, metric, columns)
    for index, column in enumerate(header, 1):
        body = [_display_width(row[index - 1]) for row in rows if index - 1 < len(row)]
        body.sort()
        peak = body[min(len(body) - 1, int(len(body) * 0.9))] if body else 0
        width = max(_display_width(column) * 1.2, peak + 3, 10)
        sheet.column_dimensions[sheet.cell(row=1, column=index).column_letter].width = min(width, 58)
    sheet.freeze_panes = "A2"


def preview_sheet(data: dict[str, Any], block: dict[str, Any]) -> tuple[list[str], list[list[Any]]]:
    return _sheet_from_block(data, block)


def render_ledger(report_data, profile_config: dict | None, out_path: Path) -> Path | None:
    config = (profile_config or {}).get("ledgers") or {}
    display = (profile_config or {}).get("number_display")
    data_dict = _report_data_to_dict(report_data)
    from openpyxl import Workbook

    workbook = Workbook()
    workbook.remove(workbook.active)
    written = 0
    for name, spec in config.items():
        metric_id = spec["metric"]
        data = _find_metric_result(data_dict, metric_id)
        if not data:
            raise ValueError(f"Ledger {name} is missing metric result {metric_id}")
        for block in spec.get("sheets", []):
            if block.get("nested"):
                header, rows = _nested_sheet(data, block)
            else:
                header, rows = _sheet_from_block(data, block)
            if not header:
                continue
            title = str(block.get("sheet_name") or block.get("title") or name)[:31]
            _write_sheet(workbook, title, header, rows, display, metric_id,
                         None if block.get("nested") else block.get("columns"))
            written += 1
    for block in _section_sheets(profile_config):
        metric_id = str(block["metric"])
        data = _find_metric_result(data_dict, metric_id)
        columns = None
        routed = block.get("type") == "table" and block.get("ledger_append")
        if not data:
            if routed:
                raise ValueError(f"台账表格缺少指标结果：{block['metric']}")
            continue
        if routed:
            from terminator.render.table_section import display_table
            _, columns, visible, _, _ = display_table(data, block)
            if block.get("province_column"):
                from terminator.render.table_provinces import append_column, with_lookup

                data = with_lookup(data, block, _find_metric_result(data_dict, block["province_column"]["metric"]))
                columns, visible = append_column(columns, visible, block, data)
            header = [str(c.get("label") or c["key"]) for c in columns]
            rows = [[_cell(table_cell(row, c["key"])) for c in columns] for row in visible]
        elif block.get("nested"):
            header, rows = _nested_sheet(data, block)
        elif block.get("type") in ("pairs", "pairs_long", "matrix", "ranked"):
            header, rows = _flatten(data, block)
        else:
            header, rows = _sheet_from_block(data, block)
        if not header:
            continue
        title = str(block.get("ledger_sheet"))[:31]
        if title in workbook.sheetnames:
            if routed:
                sheet = workbook[title]
                sheet.append([])
                _write_rows(sheet, header, rows, display, metric_id, columns)
            continue
        _write_sheet(workbook, title, header, rows, display, metric_id, columns)
        written += 1
    if not written:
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
    path = render_ledger(report_data, config, out_dir / filename)
    if not path:
        return {}
    logger.info("Written: %s" % path)
    return {"ledger": path}
