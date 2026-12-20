"""Recalculate a ledger check against cells actually written in this workbook."""
from __future__ import annotations

from dataclasses import dataclass
from math import isfinite
from typing import Annotated, Literal

from openpyxl.comments import Comment
from openpyxl.formatting.rule import CellIsRule
from openpyxl.styles import PatternFill
from openpyxl.utils.cell import get_column_letter, quote_sheetname
from pydantic import BaseModel, ConfigDict, Field, StringConstraints, TypeAdapter

from terminator.render.ledger_rows import write_excel_row

RULES_KEY = "reconciliation"
TITLE = "数字勾稽"
MAX_RULES = 100
MAX_PARTS = 240
Num = Annotated[float, Field(allow_inf_nan=False, ge=-1e14, le=1e14)]
Label = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)]


class Strict(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")


class Fixed(Strict):
    kind: Literal["fixed"]
    value: Num


class ControlMetric(Strict):
    kind: Literal["metric"]
    metric: Label


class SumColumn(Strict):
    kind: Literal["sum"]
    column: Label


class CountRows(Strict):
    kind: Literal["rows"]


class Rule(Strict):
    label: Label
    control: Annotated[Fixed | ControlMetric, Field(discriminator="kind")]
    actual: Annotated[SumColumn | CountRows, Field(discriminator="kind")]
    tolerance: Annotated[Num, Field(ge=0)] = 0


rules_adapter = TypeAdapter(Annotated[list[Rule], Field(max_length=MAX_RULES)])


def control_metric_ids(render, definitions):
    """Only existing, independent count metrics can become required consumers."""
    for _, rules in plan_rules(render, definitions).items():
        for rule in rules:
            if isinstance(rule.control, ControlMetric):
                yield rule.control.metric


def _depends_on(definitions, actual, reference):
    pending, seen = [actual], set()
    while pending:
        key = pending.pop()
        if key == reference:
            return True
        if not isinstance(key, str) or key in seen:
            continue
        seen.add(key)
        inputs = definitions.get(key, {}).get("inputs")
        if isinstance(inputs, dict):
            pending.extend(inputs.values())
    return False


def plan_rules(render, definitions, routed_names=()):
    ledgers = render.get("ledgers") or {}
    shadowed = set(routed_names)
    names = {}
    for key, spec in ledgers.items():
        for block in spec.get("sheets") or ():
            title = str(block.get("sheet_name") or block.get("title") or key)[:31].casefold()
            names[title] = names.get(title, 0) + 1
    planned = {}
    labels = set()
    for key, spec in ledgers.items():
        for i, block in enumerate(spec.get("sheets") or ()):
            if RULES_KEY not in block:
                continue
            try:
                rules = rules_adapter.validate_python(block[RULES_KEY])
            except ValueError as exc:
                raise ValueError(f"台账「{key}」第 {i + 1} 张表：数字勾稽规则格式无效") from exc
            if not rules:
                continue
            title = str(block.get("sheet_name") or block.get("title") or key)
            match = title[:31].casefold()
            if (not str(block.get("rows") or "").strip() or block.get("nested") or block.get("group_by")
                    or block.get("table_display") or "compose" in block or match in shadowed or names[match] != 1):
                raise ValueError(f"数字勾稽只绑定有明确行集、不重名且没有正文追加的普通工作表：「{title}」")
            columns = [c.get("key") for c in (block.get("columns") or ())]
            for rule in rules:
                if rule.label in labels or len(labels) >= MAX_RULES:
                    raise ValueError(f"数字勾稽最多 {MAX_RULES} 项，核对项目名称不能重复")
                labels.add(rule.label)
                if isinstance(rule.actual, SumColumn) and columns.count(rule.actual.column) != 1:
                    raise ValueError(f"数字勾稽「{rule.label}」的实际列丢失或列键重复，请重新绑定")
                if isinstance(rule.control, ControlMetric) and (
                    _depends_on(definitions, spec.get("metric"), rule.control.metric)
                    or definitions.get(rule.control.metric, {}).get("module") != "count_total"
                    or definitions.get(rule.control.metric, {}).get("scope", "default") != "default"
                ):
                    raise ValueError(f"数字勾稽「{rule.label}」请选择同方案、当前范围的独立总量指标")
            planned[(key, i)] = rules
    return planned


def definitions_of(profile):
    return {d["id"]: d for d in ((profile or {}).get("metrics") or {}).get("metrics") or ()
            if isinstance(d, dict) and "id" in d}


def _numeric(value):
    return type(value) in (int, float) and -1e14 <= value <= 1e14 and isfinite(value)


def _actual_formula(rule, parts, block, audit, data):
    coverage = data.get("rowset_coverage")
    coverage = coverage.get(audit.source) if isinstance(coverage, dict) else None
    if (data.get("_error") or audit.source != str(block.get("rows") or "").strip()
            or audit.upstream != "declared" or audit.remaining != 0 or coverage in ("limited", "unknown")
            or "结果集中的非数据行未写入" in audit.notes):
        return None, "上游未知、取数不完整或导出截取，未核对实际合计"
    if len(parts) > MAX_PARTS:
        return None, "续表超过勾稽公式容量，未核对实际合计"
    column = 1
    if isinstance(rule.actual, SumColumn):
        keys = [c.get("key") for c in block.get("columns", ())]
        column = keys.index(rule.actual.column) + 1
    col = get_column_letter(column)
    merged = []
    for sheet, count, header in parts:
        if not count:
            continue
        first, last = header + 1, header + count
        if isinstance(rule.actual, SumColumn) and any(not _numeric(sheet.cell(row, column).value)
                                                       for row in range(first, last + 1)):
            return None, "实际列有缺值、不是数值或超出精度范围，未当作零"
        address = f"{quote_sheetname(sheet.title)}!${col}${first}:${col}${last}"
        merged.append(f"ROWS({address})" if isinstance(rule.actual, CountRows) else address)
    formula = "=SUM(" + (",".join(merged) or "0") + ")"
    if len(formula) > 7800:
        return None, "实际地址过多，未核对实际合计"
    return formula, "" if merged else "已核完整范围为空，实际为零；未引用表头"


@dataclass(frozen=True)
class Written:
    rule: Rule
    source: str
    actual: str | None
    explanation: str


def written_rules(rules, parts, block, audit, data):
    for rule in rules:
        actual, reason = _actual_formula(rule, parts, block, audit, data)
        yield Written(rule, parts[0][0].title, actual, reason)


def write_reconciliation(workbook, actuals, metric_result):
    if not actuals:
        return None
    check = workbook.create_sheet(TITLE)
    write_excel_row(check, 1, ["核对项目", "应有量", "台账汇总", "差额"])
    for col, width in zip("ABCD", [40, 18, 18, 18], strict=True):
        check.column_dimensions[col].width = width
    check.freeze_panes = "A2"
    for i, entry in enumerate(actuals, 2):
        rule = entry.rule
        if isinstance(rule.control, Fixed):
            value, provenance = rule.control.value, "独立固定控制值"
        else:
            raw = metric_result(rule.control.metric)
            value = raw.get("total")
            if (raw.get("_error") or raw.get("complete") is False or raw.get("approximate") is True
                    or raw.get("truncated") is True or raw.get("status") in
                    ("failed", "error", "incomplete", "missing_source") or not _numeric(value)):
                value = None
            provenance = f"当前报告独立总量指标：{rule.control.metric}" if value is not None else "未取得独立控制值"
        write_excel_row(check, i, [rule.label, value, None, None])
        notes = [f"实际来源：{entry.source}", provenance, f"容差（含边界）：{rule.tolerance:g}"]
        if entry.explanation:
            notes.append(entry.explanation)
        check.cell(i, 1).comment = Comment("\n".join(notes), "DAT 勾稽")
        if entry.actual:
            check.cell(i, 3, entry.actual)
        if entry.actual and value is not None:
            check.cell(i, 4, f"=C{i}-B{i}")
            if rule.tolerance > 0:
                limit = str(rule.tolerance)
            else:
                limit = "0"
            check.conditional_formatting.add(f"D{i}", CellIsRule(
                operator="notBetween", formula=[f"-{limit}", limit],
                fill=PatternFill("solid", fgColor="FCD5CE"),
            ))
    workbook.calculation.calcMode = "auto"
    workbook.calculation.fullCalcOnLoad = True
    return check
