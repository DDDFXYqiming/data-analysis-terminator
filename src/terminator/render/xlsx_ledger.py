from __future__ import annotations

from copy import copy
from dataclasses import replace
from pathlib import Path
from typing import Any

from terminator.report_findings import LedgerWrittenScope

from terminator.logger import get_logger
from terminator.render.chart_ledger_route import chart_sheet, verify_chart_sheet
from terminator.render.cross_ledger_route import cross_route, plain_sheet, project_cross_rows
from terminator.render.ledger_directory import DirectoryContext, SheetAudit, business_sheet, inspect_columns, mark_columns, track_missing, worksheet_intro, write_business_directory, write_directory
from terminator.render.ledger_grouping import group_caption, group_field_label, group_titles, grouping_key, split_groups
from terminator.render.ledger_pages import LedgerPages, data_pages, page_row_limit
from terminator.render.ledger_rows import MAX_SHEET_DATA_ROWS, excel_value as _cell, select_ledger_rows, write_excel_row
from terminator.render.markdown import _report_data_to_dict
from terminator.render.number_display import alert_color, display_link, excel_format, select_rule
from terminator.render.renderers_core import _find_metric_result
from terminator.render.table_rows import table_cell

logger = get_logger()


def _display_width(value: Any) -> int:
    text = str(value or "")
    return sum(2 if ord(char) > 127 else 1 for char in text)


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


def _select_sheet_rows(data: dict[str, Any], block: dict[str, Any], audit: SheetAudit | None):
    selected = select_ledger_rows(data, block)
    if audit is not None:
        audit.source = selected.source
        audit.limit_note = selected.notice
        audit.available = selected.available
        audit.returned = selected.returned
        audit.remaining = selected.available - len(selected.rows) if selected.found else None
        audit.upstream = selected.upstream
        audit.implicit_limit = selected.implicit_limit
        audit.can_expand = selected.can_expand
        for note in selected.notes:
            audit.note(note)
    return selected


def _project_sheet_rows(rows: list[dict], block: dict, audit: SheetAudit | None):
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
    direct_or_path = "row_filter" in block or "group_by" in block
    if audit is not None:
        mark_columns(rows, columns, audit, allow_lists=direct_or_path)
    if direct_or_path:
        return header, [[_cell(table_cell(row, str(col.get("key", "")))) for col in columns] for row in rows]
    return header, _resolve([row for row in rows if isinstance(row, dict)], columns)


def _sheet_from_block(data: dict[str, Any], block: dict[str, Any], audit: SheetAudit | None = None
                      ) -> tuple[list[str], list[list[Any]]]:
    selected = _select_sheet_rows(data, block, audit)
    if audit is not None:
        inspect_columns(selected.filtered_rows, block.get("columns") or [], audit,
                        allow_lists="row_filter" in block, enforce=not selected.fallback,
                        exported=len(selected.rows), source_rows=selected.source_rows)
    return _project_sheet_rows(selected.rows, block, None)


def _grouped_sheet(data, block, audit, key):
    # Explicit grouping must never switch to a different result set.
    selected = _select_sheet_rows(data, {**block, "strict_row_source": True}, audit)
    if audit is not None:
        inspect_columns(selected.filtered_rows, block.get("columns") or [], audit,
                        allow_lists=True, enforce=True, exported=len(selected.rows),
                        source_rows=selected.source_rows)
    groups = split_groups(selected.rows, key)
    if audit is not None:
        if selected.available > len(selected.rows):
            audit.note(f"拆分前已按导出范围选取 {len(selected.rows)}/{selected.available} 行，未写入全部可用行")
        if not selected.found:
            audit.limit_note = "没有可拆分的结果集"
        if not groups:
            audit.note("所选范围没有可拆分的数据行，未生成逻辑表")
    return selected, groups


def _nested_sheet(data: dict[str, Any], block: dict[str, Any], audit: SheetAudit | None = None
                  ) -> tuple[list[str], list[list[Any]]]:
    if "row_filter" in block:
        raise ValueError("row_filter 仅支持普通工作表，不能与 nested 合用")
    if block.get("limit_unbounded") is True:
        raise ValueError("嵌套工作表请保留原外层范围，不支持导出该结果集的所有返回行")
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


def section_sheet_positions(profile_config: dict | None):
    """Use exactly the order in which body-routed worksheets will be emitted."""
    sections = ((profile_config or {}).get("content_templates") or {}).get("sections") or {}
    chapters = ((profile_config or {}).get("report") or {}).get("chapters") or []
    names = [str(item.get("id")) for chapter in chapters for item in (chapter.get("sections") or [])]
    names = [name for name in names if name in sections] or list(sections)
    for name in names:
        section = sections.get(name) or {}
        for index, row in enumerate(section.get("blocks") or []):
            if not isinstance(row, dict):
                continue
            nested = row.get("type") == "row"
            if nested and row.get("ledger_only"):
                continue
            for block in (row.get("blocks") or []) if nested else [row]:
                if (isinstance(block, dict) and block.get("delivery_mode") != "hidden"
                        and (block.get("ledger_only") or cross_route(block) or block.get("delivery_mode") == "both")
                        and block.get("ledger_sheet") and block.get("metric")):
                    yield name, index, nested, block


def _section_sheets(profile_config: dict | None, *, include_section: bool = False) -> list[dict[str, Any]]:
    count_label = ((profile_config or {}).get("content_templates") or {}).get("count_label", "数量")
    return [{"count_label": count_label, **block, **({"_ledger_section": name} if include_section else {})}
            for name, _, _, block in section_sheet_positions(profile_config)]


def ledger_table_projection(data: dict, block: dict):
    from terminator.render.table_section import display_table

    if block.get("table_display") and block.get("strict_row_source"):
        # Once a user explicitly changes the migrated sheet's scope, honor the
        # same missing / incomplete result guard as a new independent sheet.
        select_ledger_rows(data, block)
    return display_table(data, block)


def _projected_cells(columns, rows, audit=None):
    if audit is not None:
        mark_columns(rows, columns, audit, allow_lists=True)
    return ([str(c.get("label") or c["key"]) for c in columns],
            [[_cell(table_cell(row, c["key"])) for c in columns] for row in rows])


def _independent_table(data: dict, block: dict, audit=None):
    source, columns, visible, _, _ = ledger_table_projection(data, block)
    if audit is not None:
        audit.source = str(source)
        audit.limit_note = ("沿用迁入时范围：全部返回行（不代表业务全量）" if block.get("limit_unbounded") else
                            f"最多 {block.get('limit', 2000 if data.get('pivotSeries') else 200)} 行")
        if table_cell(data, str(source)) is None:
            audit.note("配置行集缺失；" + ("没有换用其他结果集" if block.get("strict_row_source") else
                                         "兼容原表取数规则，可能使用其他结果"))
    header, rows = _projected_cells(columns, visible, audit)
    return header, rows, columns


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
                columns: list[dict] | None = None, *, header_index: int = 1) -> int:
    from openpyxl.comments import Comment
    from terminator.progress import job_stop_checkpoint

    stop = job_stop_checkpoint.get()
    write_excel_row(sheet, header_index, header)
    columns = columns or []
    rules = [select_rule(display, metric, columns[i] if i < len(columns) else {})[0] for i in range(len(header))]
    for i, rule in enumerate(rules, 1):
        column = columns[i - 1] if i <= len(columns) else {}
        note = column.get("note")
        authored = note.strip() if isinstance(note, str) else ""
        notes = [f"业务说明：{authored}"] if authored else []
        rule = rule or {}
        if rule.get("compact"):
            notes.append("正文的万/亿是显示简写，此列保留原始单位和数值，未换算。")
        if rule.get("kind") == "ratio" and rule.get("symbol") is False:
            notes.append("比例保留原值；Excel 百分比显示需要百分号。")
        if rule.get("missing") not in (None, ""):
            notes.append("无值单元格在 Excel 中仍留空，不写入替代文字。")
        if rule.get("max_chars") or rule.get("kind") == "date":
            notes.append("保留原始文本与类型，不将字符串改成日期或截断存值。")
        if notes:
            sheet.cell(header_index, i).comment = Comment("\n".join(notes), "DAT 台账" if authored else "DAT 显示格式")
    if not any(rules):
        for index, row in enumerate(rows, header_index + 1):
            if stop is not None and (index - header_index - 1) % 256 == 0:
                stop()
            write_excel_row(sheet, index, row)
        return header_index
    for index, row in enumerate(rows, header_index + 1):
        if stop is not None and (index - header_index - 1) % 256 == 0:
            stop()
        write_excel_row(sheet, index, row)
        for i, (value, rule) in enumerate(zip(row, rules), 1):
            if not rule:
                continue
            cell = sheet.cell(index, i)
            old = columns[i-1].get("format") if i <= len(columns) else None
            native = excel_format(cell.value, rule, old)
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
                 columns: list[dict] | None = None, *, position: int | None = None, intro=()):
    sheet = workbook.create_sheet(title=title, index=position)
    for row, text in enumerate(intro, 1):
        write_excel_row(sheet, row, [text])
    header_row = 1 + len(intro)
    _write_rows(sheet, header, rows, display, metric, columns, header_index=header_row)
    for index, column in enumerate(header, 1):
        body = [_display_width(row[index - 1]) for row in rows if index - 1 < len(row)]
        body.sort()
        peak = body[min(len(body) - 1, int(len(body) * 0.9))] if body else 0
        width = max(_display_width(column) * 1.2, peak + 3, 10)
        sheet.column_dimensions[sheet.cell(row=header_row, column=index).column_letter].width = min(width, 58)
    sheet.freeze_panes = f"A{header_row+1}"
    if intro:
        from openpyxl.utils.cell import get_column_letter
        sheet.auto_filter.ref = f"A{header_row}:{get_column_letter(len(header))}{header_row + len(rows)}"
    return sheet


def preview_sheet(data: dict[str, Any], block: dict[str, Any], audit: SheetAudit | None = None
                  ) -> tuple[list[str], list[list[Any]]]:
    capacity = page_row_limit(block)
    if key := grouping_key(block):
        selected, groups = _grouped_sheet(data, block, audit, key)
        header, rows = _project_sheet_rows(selected.rows, block, audit)
        if audit is not None and groups:
            physical_count = sum(data_pages(len(group.rows), capacity) for group in groups)
            sample = "、".join(f"{group_caption(group)} {len(group.rows)} 行" for group in groups[:6])
            other = "、…" if len(groups) > 6 else ""
            audit.note(f"按 {group_field_label(block, key)} 拆为 {len(groups)} 张逻辑表（含续表共 {physical_count} 张）：{sample}{other}")
        return header, rows
    if block.get("table_display") is True:
        header, rows, _ = _independent_table(data, block, audit)
    else:
        prepare = _nested_sheet if block.get("nested") else _sheet_from_block
        header, rows = prepare(data, block, audit)
    if audit is not None and header and len(rows) > capacity:
        audit.note(f"将分成 {data_pages(len(rows), capacity)} 张连续工作表，每张最多 {capacity} 行")
    return header, rows


def configured_route_names(render: dict | None) -> set[str]:
    return {str(block["ledger_sheet"])[:31].casefold() for _, _, _, block in section_sheet_positions(render)}


def compose_source_projection(data: dict, block: dict, audit: SheetAudit):
    if block.get("table_display") is True:
        _, rows, columns = _independent_table(data, block, audit)
    else:
        columns = block["columns"]
        _, rows = _sheet_from_block(data, block, audit)
    return [column["key"] for column in columns], rows


def render_ledger(report_data, profile_config: dict | None, out_path: Path,
                  *, full_profile: dict | None = None,
                  receipt: list[LedgerWrittenScope] | None = None) -> Path | None:
    config = (profile_config or {}).get("ledgers") or {}
    display = (profile_config or {}).get("number_display")
    data_dict = _report_data_to_dict(report_data)
    from openpyxl import Workbook
    from terminator.render.ledger_compose import composed_rows, resolve_composition, validate_composition_sources, workbook_sources
    from terminator.render.ledger_reconciliation import (
        definitions_of, plan_rules, collect_checks, write_reconciliation, Written,
    )

    workbook = Workbook()
    workbook.remove(workbook.active)
    has_directory = (profile_config or {}).get("ledger_directory") is True
    has_business = (profile_config or {}).get("ledger_business_directory") is True
    collect_directory = has_directory or has_business
    entries: list[SheetAudit] = []
    written_scopes: list[LedgerWrittenScope] = []
    sections = _section_sheets(profile_config, include_section=True)
    compose_sources = workbook_sources(config)
    routed_names = {str(block["ledger_sheet"])[:31].casefold() for block in sections}
    definitions = definitions_of(full_profile)
    reconciliation = plan_rules(profile_config or {}, definitions, routed_names)
    actuals, checked_slots = collect_checks(reconciliation, profile_config or {})
    check_writes = {}
    pages = LedgerPages(workbook, [
        str(block.get("sheet_name") or block.get("title") or name)
        for name, spec in config.items() for block in spec.get("sheets", [])
    ] + [str(block["ledger_sheet"]) for block in sections])

    known_sections = {str(section.get("id")) for chapter in ((full_profile or {}).get("report") or {}).get("chapters") or []
                      for section in chapter.get("sections") or []}

    def audit_for(requested, metric, block):
        associated = block.get("migrated_section")
        section = block.get("_ledger_section") or (associated if isinstance(associated, str) and associated in known_sections else None)
        item = SheetAudit(str(requested), str(metric), section,
                          str(block.get("rows") or ""), "row_filter" in block,
                          business=business_sheet(block) if has_business and not block.get("_ledger_section") else business_sheet({}))
        if collect_directory:
            entries.append(item)
        return item

    def recorded(audit, parts, total):
        if audit is None:
            return
        source_notes = tuple(audit.notes)
        for number, (sheet, rows, header_row) in enumerate(parts, 1):
            entry = audit
            if number > 1:
                entry = replace(audit, available=None, returned=None, remaining=None, notes=list(source_notes))
                if collect_directory:
                    entries.append(entry)
            entry.worksheet, entry.written, entry.header_row = sheet.title, rows, header_row
            if len(parts) > 1:
                entry.total_written = total
                entry.note(f"连续分表 {number}/{len(parts)}；本数据段共 {total} 行")
            elif not rows and not entry.notes:
                entry.note("上游结果不完整，未写入数据行" if entry.upstream == "limited" else "所选口径没有数据行")

    def scope_written(audit, rows, page_count):
        if receipt is None:
            return
        found = audit.returned is not None
        written_scopes.append({
            "table": audit.requested[:240], "metric": audit.metric[:240], "source": audit.source[:240],
            "returned": audit.returned, "filtered": audit.available if found else None,
            "written": rows, "remaining": audit.remaining, "pages": page_count,
            "upstream": audit.upstream or "unknown", "implicitLimit": audit.implicit_limit,
        })

    def emit(title, header, rows, capacity, metric, columns, audit, *,
             append=False, apply_display=True, capture_scope=True, checks=None, intro=()):
        cell_display = display if apply_display else None
        group = pages.groups.get(title) if append else None
        parts = []
        offset = 0
        if group:
            sheet = group.pages[-1]
            header_row = sheet.max_row + 2  # One separator before a later segment.
            available = group.capacity + 1 - header_row
            if available >= (1 if rows else 0):
                portion = rows[:available]
                _write_rows(sheet, header, portion, cell_display, metric, columns, header_index=header_row)
                offset = len(portion)
                parts.append((sheet, offset, header_row))
            # Appended segments respect the original sheet's capacity.
            capacity = group.capacity
        while (not parts) or offset < len(rows):
            portion = rows[offset:offset + capacity]
            if group is None:
                sheet = _write_sheet(workbook, title, header, portion, cell_display, metric, columns, intro=intro)
                group = pages.register(sheet, capacity)
            else:
                title = pages.next_title(group)
                index = workbook.index(group.pages[-1]) + 1
                sheet = _write_sheet(workbook, title, header, portion, cell_display, metric, columns, position=index, intro=intro)
                pages.add(group, sheet)
            parts.append((sheet, len(portion), 1 + len(intro)))
            offset += len(portion)
        actual = sum(count for _, count, _ in parts)
        if metric and isinstance(columns, list) and len(columns) == len(header):
            result = _find_metric_result(data_dict, metric)
            if rule_facts := result.get("sharedThresholds") if isinstance(result, dict) else None:
                from openpyxl.comments import Comment
                from terminator.analysis.shared_thresholds import PURPOSE, published_notes
                from terminator.business_rule_audit import note_use

                for index, fact in published_notes(rule_facts, columns):
                    for sheet, _, header_row in parts:
                        cell = sheet.cell(header_row, index)
                        existing = cell.comment
                        text = existing.text + "\n" if existing else ""
                        cell.comment = Comment(text + fact["text"], existing.author if existing else "DAT 业务规则")
                        note_use(fact, kind=PURPOSE, location=sheet.title, metric=metric)
        recorded(audit, parts, actual)
        if capture_scope:
            scope_written(audit, actual, len(parts))
        if checks:
            slot, block, data = checks
            check_writes[slot] = Written(parts, block, audit, data)
        return actual, len(parts)

    written = 0
    for name, spec in config.items():
        metric_id = spec["metric"]
        data = _find_metric_result(data_dict, metric_id)
        for block_index, block in enumerate(spec.get("sheets", [])):
            requested = str(block.get("sheet_name") or block.get("title") or name)
            intro = worksheet_intro({**block, "sheet_name": requested}, routed_names)
            if plan := resolve_composition(block, compose_sources, routed_names):
                if full_profile is not None:
                    validate_composition_sources(plan, definitions)
                audit = audit_for(requested, "多表合并", block)
                header, rows = composed_rows(
                    block, plan, lambda mid: _find_metric_result(data_dict, mid),
                    compose_source_projection, audit or SheetAudit(requested, "多表合并"),
                )
                emit(requested, header, rows, page_row_limit(block), "", None, audit, apply_display=False)
                written += 1
                continue
            if not data:
                raise ValueError(f"Ledger {name} is missing metric result {metric_id}")
            audit = audit_for(requested, metric_id, block)
            if audit is not None:
                track_missing(data, audit)
            columns = block.get("columns")
            if key := grouping_key(block):
                if any(str(section["ledger_sheet"])[:31].casefold() == requested[:31].casefold() for section in sections):
                    raise ValueError("当前工作表还用于章节台账，解除旧路由后才能按列拆分")
                _, groups = _grouped_sheet(data, block, audit, key)
                if not groups:
                    continue
                reserved = pages.reserved | {title.casefold() for title in workbook.sheetnames}
                titles = group_titles(requested, groups, reserved)
                pages.reserved.update(title.casefold() for title in titles)
                capacity = page_row_limit(block)
                label = group_field_label(block, key)
                template = replace(audit, notes=list(audit.notes)) if audit is not None else None
                total_group_rows = total_group_pages = 0
                for index, (title, group) in enumerate(zip(titles, groups, strict=True)):
                    entry = None
                    if audit is not None:
                        entry = audit if index == 0 else replace(template, notes=list(template.notes))
                        # Returned/filtered totals belong to the configured source, not
                        # each per-group logical sheet.
                        entry.available = entry.returned = entry.remaining = None
                        if index > 0 and collect_directory:
                            entries.append(entry)
                        entry.note(f"按 {label} 拆分：{group_caption(group)}")
                    header, rows = _project_sheet_rows(group.rows, block, entry)
                    page_written, page_count = emit(title, header, rows, capacity, metric_id, columns,
                                                    entry, capture_scope=False)
                    total_group_rows += page_written
                    total_group_pages += page_count
                    written += 1
                if template is not None:
                    scope_written(template, total_group_rows, total_group_pages)
                continue
            if block.get("table_display") is True:
                header, rows, columns = _independent_table(data, block, audit)
            elif block.get("nested"):
                header, rows = _nested_sheet(data, block, audit)
                columns = None
            else:
                header, rows = _sheet_from_block(data, block, audit)
            if not header:
                if audit is not None:
                    audit.note("没有可写出的表头")
                continue
            slot = (name, block_index)
            capacity = min(page_row_limit(block), MAX_SHEET_DATA_ROWS - len(intro))
            emit(requested[:31], header, rows, capacity, metric_id, columns, audit, intro=intro,
                 checks=(slot, block, data) if slot in checked_slots else None)
            written += 1
    for block in sections:
        grouping_key(block)  # Splitting is not supported for body-routed sheets.
        metric_id = str(block["metric"])
        requested = str(block.get("ledger_sheet"))
        audit = audit_for(requested, metric_id, block)
        data = _find_metric_result(data_dict, metric_id)
        columns = None
        routed = block.get("type") == "table" and block.get("ledger_append")
        cross = cross_route(block)
        chart = chart_sheet(block)
        plain = plain_sheet(block)
        if not data:
            if routed or cross or chart or plain:
                raise ValueError(f"台账表格缺少指标结果：{block['metric']}")
            if audit is not None:
                audit.note("缺少指标结果")
            continue
        if audit is not None:
            track_missing(data, audit)
        if cross:
            columns, visible = project_cross_rows(data, block, audit)
            header, rows = _projected_cells(columns, visible, audit)
        elif chart:
            verify_chart_sheet(data, chart)
            header, rows = _sheet_from_block(data, chart, audit)
            columns = chart["columns"]
        elif plain:
            header, rows = _sheet_from_block(data, plain, audit)
            columns = plain["columns"]
        elif routed:
            source, columns, visible, _, _ = ledger_table_projection(data, block)
            if audit is not None:
                audit.source = str(source)
                audit.limit_note = "沿用正文表格展示范围"
                if table_cell(data, str(source)) is None:
                    audit.note("配置行集缺失；正文兼容逻辑可能使用其他结果")
            if block.get("province_column"):
                from terminator.render.table_provinces import append_column, with_lookup

                data = with_lookup(data, block, _find_metric_result(data_dict, block["province_column"]["metric"]))
                columns, visible = append_column(columns, visible, block, data)
            header, rows = _projected_cells(columns, visible, audit)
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
        existing = title in pages.groups
        if (cross or chart or plain) and any(name.casefold() == title.casefold() for name in workbook.sheetnames):
            raise ValueError(f"目标工作表「{title}」重名；没有覆盖或追加")
        if existing and not routed:
            if audit is not None:
                audit.note("工作表重名；沿用旧规则跳过这个数据段")
            continue
        emit(title, header, rows, page_row_limit(block), metric_id, columns, audit, append=routed)
        written += 1
    checks_sheet = write_reconciliation(workbook, actuals, check_writes, lambda mid: _find_metric_result(data_dict, mid))
    if checks_sheet is not None and collect_directory:
        audit = SheetAudit(checks_sheet.title, "数字勾稽", source="正式数据区公式与独立控制",
                           written=len(actuals), worksheet=checks_sheet.title)
        audit.note("差额为台账汇总减控制值；不可核对的范围不报零，原因见项目批注")
        entries.append(audit)
    if entries:
        directory_context = DirectoryContext.build(full_profile, data_dict, profile_config or {})
        if has_directory:
            write_directory(workbook, entries, directory_context)
        if has_business:
            write_business_directory(workbook, entries, directory_context)
    if not written and not entries:
        return None
    out_path.parent.mkdir(parents=True, exist_ok=True)
    workbook.save(out_path)
    if receipt is not None:
        receipt.extend(written_scopes)
    return out_path


def render_all_ledger(report_data, out_dir: Path, profile_path: str | None = None, *,
                      receipt: list[LedgerWrittenScope] | None = None) -> dict[str, Path]:
    from terminator.config.profile import load_profile

    profile = load_profile(profile_path)
    config = profile.get("render") or {}
    ledgers = config.get("ledgers") or {}
    if not ledgers and not _section_sheets(config):
        return {}
    filename = str(config.get("ledger_filename") or "分析台账.xlsx")
    path = render_ledger(report_data, config, out_dir / filename, full_profile=profile, receipt=receipt)
    if not path:
        return {}
    logger.info("Written: %s" % path)
    return {"ledger": path}
