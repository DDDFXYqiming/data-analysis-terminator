"""Recalculate a ledger check against cells actually written in this workbook."""
from __future__ import annotations

from dataclasses import dataclass
from math import isfinite
from re import fullmatch
from typing import Annotated, Literal

from openpyxl.comments import Comment
from openpyxl.formatting.rule import CellIsRule
from openpyxl.styles import PatternFill
from openpyxl.utils.cell import get_column_letter, quote_sheetname
from pydantic import BaseModel, ConfigDict, Field, StringConstraints, TypeAdapter

from terminator.analysis.metrics.result_contract import EXACT_DURATION_ROWSETS, composition_coverage, describe
from terminator.render.ledger_rows import write_excel_row
from terminator.render.table_rows import table_cell

RULES_KEY = "reconciliation"
SHEET_ID = "reconciliation_id"
SheetID = Annotated[str, StringConstraints(pattern=r"^[a-z0-9][a-z0-9_-]{0,79}$")]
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
    field: Label | None = None


class ControlCell(Strict):
    kind: Literal["cell"]
    table: SheetID
    column: Label
    keys: Annotated[dict[Label, Label], Field(min_length=2, max_length=2)]


def controlled_columns(definition, row_set):
    """Only explicitly authorized public receipt/personnel numeric facts."""
    if (definition.get("module") != "auxiliary_evidence"
            or definition.get("scope", "default") != "default"
            or not definition.get("evidence_source")):
        return ()
    if definition.get("evidence_mode") == "personnel" and row_set == "rows":
        return ("people",)
    if definition.get("evidence_mode") == "feedback" and row_set == "receipt_rows":
        return ("feedback_count", "receipts", "pending")
    return ()


class SumColumn(Strict):
    kind: Literal["sum"]
    column: Label


class CountRows(Strict):
    kind: Literal["rows"]


class Criterion(Strict):
    column: Label
    value: Label | Num


class Term(Strict):
    table: SheetID | None = None  # None means the sheet holding the rule.
    kind: Literal["sum", "rows"]
    column: Label | None = None
    sign: Literal["add", "subtract"] = "add"
    where: Annotated[list[Criterion], Field(max_length=3)] = Field(default_factory=list)


class Combine(Strict):
    kind: Literal["combine"]
    terms: Annotated[list[Term], Field(min_length=1, max_length=12)]


class Rule(Strict):
    label: Label
    control: Annotated[Fixed | ControlMetric | ControlCell, Field(discriminator="kind")]
    actual: Annotated[SumColumn | CountRows | Combine, Field(discriminator="kind")]
    tolerance: Annotated[Num, Field(ge=0)] = 0


rules_adapter = TypeAdapter(Annotated[list[Rule], Field(max_length=MAX_RULES)])


def configured_control_metrics(render):
    """Read configured references for diagnostics, even when the rules are not valid."""
    for (ledger, index), (_, title, block) in sheet_bindings(render, validate_ids=False)[1].items():
        rules = block.get(RULES_KEY)
        if not isinstance(rules, list):
            continue
        for number, rule in enumerate(rules, 1):
            control = rule.get("control") if isinstance(rule, dict) else None
            if not isinstance(control, dict) or control.get("kind") != "metric":
                continue
            metric = control.get("metric")
            if isinstance(metric, str) and metric:
                yield metric, f"台账「{ledger}」/ 工作表「{title}」(第 {index + 1} 张) / 勾稽「{rule.get('label') or number}」/ 控制字段「{control.get('field') or 'total'}」"


class ReconciliationConfigurationError(ValueError):
    def __init__(self, message, *, where, target):
        super().__init__(message)
        self.where, self.target = where, target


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


def sheet_bindings(render, *, validate_ids=True):
    ids, specs = {}, {}
    for name, spec in (render.get("ledgers") or {}).items():
        for i, block in enumerate(spec.get("sheets") or ()):
            slot = (name, i)
            title = str(block.get("sheet_name") or block.get("title") or name)
            specs[slot] = (spec.get("metric"), title, block)
            if validate_ids and SHEET_ID in block:
                token = TypeAdapter(SheetID).validate_python(block[SHEET_ID])
                if token in ids:
                    raise ValueError("工作表勾稽标识重复，不能猜选来源")
                ids[token] = slot
    return ids, specs


def source_terms(rule, slot, ids):
    if isinstance(rule.actual, Combine):
        for term in rule.actual.terms:
            if term.table is not None and term.table not in ids:
                raise ValueError(f"数字勾稽「{rule.label}」所选工作表已移除，请重新绑定")
            yield ids[term.table] if term.table is not None else slot, term
    else:
        yield slot, Term(kind=rule.actual.kind, column=getattr(rule.actual, "column", None))


def _declared_control(definitions, control):
    definition = definitions.get(control.metric) or {}
    if definition.get("scope", "default") != "default":
        return False
    if definition.get("module") == "count_total":
        return control.field in (None, "total")
    if definition.get("module") != "aggregate" or not control.field or not control.field.startswith("values."):
        return False
    params = definition.get("analysis") or definition
    if not isinstance(params, dict) or params.get("dimensions"):
        return False
    contract = describe("aggregate", params).get("scalars", {}).get(control.field, {})
    return contract.get("type") in {"integer", "number"}


def plan_rules(render, definitions, routed_names=()):
    ids, specs = sheet_bindings(render)
    shadowed = set(routed_names)
    names = {}
    for _, title, _ in specs.values():
        match = title[:31].casefold()
        names[match] = names.get(match, 0) + 1

    def eligible(title, block):
        match = title[:31].casefold()
        if (not str(block.get("rows") or "").strip() or block.get("nested") or "group_by" in block
                or block.get("table_display") or "compose" in block or match in shadowed or names[match] != 1):
            raise ValueError(f"数字勾稽只绑定有明确行集、不重名且没有正文追加的普通工作表：「{title}」")

    planned, labels = {}, set()
    for slot, (_, title, block) in specs.items():
        if RULES_KEY not in block:
            continue
        try:
            rules = rules_adapter.validate_python(block[RULES_KEY])
        except ValueError as exc:
            raise ReconciliationConfigurationError(f"工作表「{title}」：数字勾稽规则格式无效",
                where=f"台账「{slot[0]}」/ 工作表「{title}」(第 {slot[1] + 1} 张)", target=title) from exc
        if not rules:
            continue
        eligible(title, block)
        for rule in rules:
            ledger, index = slot
            owner = specs[slot][1]
            where = f"台账「{ledger}」/ 工作表「{owner}」(第 {index + 1} 张) / 勾稽「{rule.label}」"
            if rule.label in labels or len(labels) >= MAX_RULES:
                raise ValueError(f"数字勾稽最多 {MAX_RULES} 项，核对项目名称不能重复")
            labels.add(rule.label)
            sources = set()
            for target, term in source_terms(rule, slot, ids):
                metric, title, source = specs[target]
                eligible(title, source)
                sources.add(metric)
                columns = [c.get("key") for c in (source.get("columns") or ())]
                if ((term.kind == "sum" and columns.count(term.column) != 1)
                        or (term.kind == "rows" and term.column is not None)
                        or any(columns.count(c.column) != 1 for c in term.where)
                        or len({c.column for c in term.where}) != len(term.where)):
                    raise ReconciliationConfigurationError(
                        f"数字勾稽「{rule.label}」的实际列丢失或列键重复，请重新绑定",
                        where=f"{where} / 实际工作表「{title}」", target=str(metric or title))
            if isinstance(rule.control, ControlCell):
                control = rule.control
                if control.table not in ids:
                    raise ValueError(f"数字勾稽「{rule.label}」所选独立控制工作表已移除")
                metric, title, source = specs[ids[control.table]]
                eligible(title, source)
                columns = [c.get("key") for c in (source.get("columns") or ())]
                if (set(control.keys) != {"period", "region"}
                        or not fullmatch(r"[1-9][0-9]{3}-(?:0[1-9]|1[0-2])", control.keys["period"])
                        or "row_filter" in source
                        or control.column not in controlled_columns(definitions.get(metric, {}), source.get("rows"))
                        or any(columns.count(key) != 1 for key in (*control.keys, control.column))
                        or any(_depends_on(definitions, other, metric) or _depends_on(definitions, metric, other) for other in sources)):
                    raise ValueError(f"数字勾稽「{rule.label}」请选择独立授权的人员或回执表及唯一账期、地区与数值字段")
            if isinstance(rule.control, ControlMetric):
                control = rule.control
                field = control.field or "total"
                reason = ("控制指标没有定义" if control.metric not in definitions else
                          "控制指标与实际侧存在上下游依赖，不能作为独立总量或控制量"
                          if any(_depends_on(definitions, metric, control.metric)
                                 or _depends_on(definitions, control.metric, metric) for metric in sources) else
                          "控制字段不是当前范围已声明的数值型公开标量" if not _declared_control(definitions, control) else "")
                if reason:
                    raise ReconciliationConfigurationError(
                        f"数字勾稽「{rule.label}」：{reason}（{control.metric} / {field}）",
                        where=f"{where} / 控制字段「{field}」", target=control.metric)
        planned[slot] = rules
    return planned


def bound_sheet_ids(ledgers):
    """Expose only referenced identities to the existing replacement guard."""
    active = set()
    for spec in (ledgers or {}).values():
        for block in spec.get("sheets") or ():
            token = block.get(SHEET_ID)
            if token and block.get(RULES_KEY):
                active.add(token)
            for rule in block.get(RULES_KEY) or ():
                actual = rule.get("actual") or {} if isinstance(rule, dict) else {}
                control = rule.get("control") if isinstance(rule, dict) else None
                if isinstance(control, dict) and control.get("kind") == "cell" and isinstance(control.get("table"), str):
                    active.add(control["table"])
                for term in actual.get("terms") or () if isinstance(actual, dict) else ():
                    if isinstance(term, dict) and isinstance(term.get("table"), str):
                        active.add(term["table"])
    return active


def definitions_of(profile):
    return {d["id"]: d for d in ((profile or {}).get("metrics") or {}).get("metrics") or ()
            if isinstance(d, dict) and "id" in d}


def _numeric(value):
    return type(value) in (int, float) and -1e14 <= value <= 1e14 and isfinite(value)


@dataclass
class Written:
    parts: list
    block: dict
    audit: object
    data: dict


def collect_checks(plan, render):
    ids, specs = sheet_bindings(render)
    entries = [(rule, specs[slot][1], list(source_terms(rule, slot, ids)), ids[rule.control.table] if isinstance(rule.control, ControlCell) else None)
               for slot, rules in plan.items() for rule in rules]
    return entries, ({key for _, _, terms, _ in entries for key, _ in terms}
                     | {source for _, _, _, source in entries if source is not None})


def _trusted(parts_info):
    if parts_info is None:
        return False
    audit, data = parts_info.audit, parts_info.data
    scoped_partition = audit.source in EXACT_DURATION_ROWSETS
    return (audit.source == str(parts_info.block.get("rows") or "").strip()
            and (not scoped_partition or audit.available == audit.returned)
            and audit.remaining == 0 and composition_coverage(data, audit.source) == "complete"
            and not data.get("mock") and not data.get("sample")
            and "结果集中的非数据行未写入" not in audit.notes)


def _control_cell(bound, control):
    if not _trusted(bound):
        return None, "独立控制表未获完整授权范围依据"
    columns = [c.get("key") for c in bound.block["columns"]]
    indexes = {columns.index(key) + 1: value for key, value in control.keys.items()}
    col = columns.index(control.column) + 1
    candidates = [(sheet, row) for sheet, n, header in bound.parts for row in range(header + 1, header + n + 1)
                  if all(sheet.cell(row, i).value == value for i, value in indexes.items())]
    if len(candidates) != 1:
        return None, "控制业务键没有唯一匹配，未计算差额"
    sheet, row = candidates[0]
    if not _numeric(sheet.cell(row, col).value):
        return None, "引用控制格没有有效数值，未计算差额"
    addr = f"{quote_sheetname(sheet.title)}!${get_column_letter(col)}${row}"
    return f'=IF(ISNUMBER({addr}),{addr},"")', f"同册独立授权控制格：{sheet.title} · {control.column}"


def _actual_formula(parts_info, term, row, metadata):
    if parts_info is None:
        return None, "未找到正式数据区，未核对实际合计"
    parts, block = parts_info.parts, parts_info.block
    if not _trusted(parts_info):
        audit, data = parts_info.audit, parts_info.data
        if audit.source in EXACT_DURATION_ROWSETS:
            coverage = composition_coverage(data, audit.source)
            if coverage == "unavailable":
                return None, "上游不可用或未获授权，未核对实际合计"
            if coverage == "limited" or audit.remaining or data.get("sample") or data.get("mock"):
                return None, "上游不完整、使用样本或台账只导出部分数据，未核对实际合计"
            if coverage == "complete" and audit.filter_used and audit.available != audit.returned:
                return None, "台账筛选排除部分原范围分组或档位，未核对实际合计"
        return None, "上游未知、取数不完整或导出截取，未核对实际合计"
    if len(parts) > MAX_PARTS:
        return None, "续表超过勾稽公式容量，未核对实际合计"
    keys = [c.get("key") for c in block.get("columns", ())]
    column = keys.index(term.column) + 1 if term.kind == "sum" else 1
    where = [(keys.index(c.column) + 1, c.value) for c in term.where]

    def literal(value):
        # Excel's criteria language treats wildcards specially. Keep comparison
        # values in literal cells and escape glob characters, never as formula text.
        if isinstance(value, str):
            value = "=" + value.replace("~", "~~").replace("*", "~*").replace("?", "~?")
        metadata.append(value)
        return f"${get_column_letter(6 + len(metadata) - 1)}${row}"

    arguments = [(col, literal(value), value) for col, value in where]
    merged = []
    for sheet, count, header in parts:
        if not count:
            continue
        first, last = header + 1, header + count

        def ref(index):
            col = get_column_letter(index)
            return f"{quote_sheetname(sheet.title)}!${col}${first}:${col}${last}"

        if term.kind == "sum" and any(not _numeric(sheet.cell(r, column).value) for r in range(first, last + 1)):
            return None, "实际列有缺值、不是数值或超出精度范围，未当作零"
        if any(not (type(sheet.cell(r, col).value) is str and sheet.cell(r, col).value
                    if isinstance(value, str) else _numeric(sheet.cell(r, col).value))
               for col, _, value in arguments for r in range(first, last + 1)):
            return None, "条件列有空值或存储类型不符，未当作零"
        if not arguments:
            merged.append(f"ROWS({ref(column)})" if term.kind == "rows" else ref(column))
        else:
            compare = ",".join(f"{ref(index)},{cell}" for index, cell, _ in arguments)
            merged.append(f"COUNTIFS({compare})" if term.kind == "rows" else f"SUMIFS({ref(column)},{compare})")
    return "SUM(" + (",".join(merged) or "0") + ")", "" if merged else "已核完整范围为空，实际为零；未引用表头"


def _compile(terms, writes, index):
    signed, notes, metadata = [], [], []
    units = set()
    for slot, term in terms:
        bound = writes.get(slot)
        raw = (bound.data.get("units") or {}) if bound else {}
        unit = raw.get(term.column) if isinstance(raw, dict) and term.kind == "sum" else None
        if isinstance(unit, str) and unit.strip():
            units.add(unit.strip())
    if len(units) > 1:
        return None, "实际项的已声明单位不同，不能直接加减", []
    for slot, term in terms:
        code, note = _actual_formula(writes.get(slot), term, index, metadata)
        if not code:
            return None, note, []
        signed.append(("+" if term.sign == "add" else "-") + code)
        if note:
            notes.append(note)
    formula = "=" + "".join(signed).removeprefix("+")
    if len(formula) > 7800:
        return None, "实际地址过多，未核对实际合计", []
    return formula, "；".join(dict.fromkeys(notes)), metadata


def write_reconciliation(workbook, actuals, writes, metric_result):
    if not actuals:
        return None
    check = workbook.create_sheet(TITLE)
    write_excel_row(check, 1, ["核对项目", "应有量", "台账汇总", "差额"])
    for col, width in zip("ABCD", [40, 18, 18, 18], strict=True):
        check.column_dimensions[col].width = width
    check.freeze_panes = "A2"
    for i, (rule, title, terms, control_slot) in enumerate(actuals, 2):
        actual, explanation, metadata = _compile(terms, writes, i)
        if isinstance(rule.control, Fixed):
            value, provenance = rule.control.value, "独立固定控制值"
        elif isinstance(rule.control, ControlCell):
            value, provenance = _control_cell(writes.get(control_slot), rule.control)
        else:
            raw = metric_result(rule.control.metric)
            field = rule.control.field or "total"
            value = table_cell(raw, field)
            if (raw.get("_error") or raw.get("errors") or raw.get("mock") or raw.get("sample")
                    or raw.get("complete") is False or raw.get("approximate") is True or raw.get("truncated")
                    or raw.get("status") in ("failed", "error", "incomplete", "missing_source", "denied",
                                             "partial", "unknown", "unavailable", "incompatible")
                    or field.startswith("values.") and raw.get("complete") is not True or not _numeric(value)):
                value = None
            provenance = (f"当前报告独立指标：{rule.control.metric}.{field}" if value is not None
                          else "未取得独立控制值或完整范围依据")
        write_excel_row(check, i, [rule.label, value, None, None])
        if isinstance(rule.control, ControlCell) and value is not None:
            check.cell(i, 2, value)
        sources = [writes[slot].parts[0][0].title for slot, _ in terms if slot in writes]
        notes = [f"实际来源：{'、'.join(dict.fromkeys(sources)) or title}", provenance, f"容差（含边界）：{rule.tolerance:g}"]
        if explanation:
            notes.append(explanation)
        check.cell(i, 1).comment = Comment("\n".join(notes), "DAT 勾稽")
        if actual:
            check.cell(i, 3, actual)
            for j, item in enumerate(metadata, 6):
                cell = check.cell(i, j, item)
                if isinstance(item, str):
                    cell.data_type = "s"
                check.column_dimensions[get_column_letter(j)].hidden = True
        if actual and value is not None:
            difference = (f'=IF(AND(ISNUMBER(B{i}),ISNUMBER(C{i})),C{i}-B{i},"")'
                          if isinstance(rule.control, ControlCell) else f"=C{i}-B{i}")
            check.cell(i, 4, difference)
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
