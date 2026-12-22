"""Assemble an explicit union of already configured workbook row selections."""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
import math
import re
from typing import Any, Callable

from terminator.render.ledger_directory import SheetAudit, track_missing
from terminator.render.ledger_pages import data_pages, page_row_limit
from terminator.render.table_rows import table_cell

MAX_COMPOSE_ROWS = 200_000
MAX_COMPOSE_SOURCES = 12
MAX_COMPOSE_COLUMNS = 100
COMPOSE_ROW_KEY = "__composed__"
TRACE_HEADERS = ("来源工作表", "来源记录数")
_BANNED = re.compile(r"[\x00-\x1f\\/?*:\[\]]|^'|'$")
_RESERVED = re.compile(r"^目录\d*$| \(续\d+\)$")


@dataclass(frozen=True)
class SourceSheet:
    name: str
    metric: str
    block: dict


@dataclass(frozen=True)
class Composition:
    sources: list[SourceSheet]
    keys: list[str]
    labels: list[str]
    exact: bool


def _title(ledger: str, block: dict) -> str:
    # Follow the existing renderer's lookup for legacy direct sheet titles.
    return str(block.get("sheet_name") or block.get("title") or ledger)[:31]


def _columns(block: dict) -> dict[str, str]:
    result = {}
    if not isinstance(block.get("columns"), list) or not block["columns"]:
        raise ValueError("请先明确导出字段")
    for entry in block["columns"]:
        if not isinstance(entry, dict):
            raise ValueError("字段配置不是对象")
        key = entry.get("key")
        if not isinstance(key, str) or not key or key.strip() != key or key in result or entry.get("header_hidden"):
            raise ValueError("字段必须使用唯一、可见的原字段键")
        label = entry.get("label") or key
        if not isinstance(label, str) or not label.strip():
            raise ValueError("字段缺少列名")
        result[key] = label
    return result


def workbook_sources(config: dict) -> dict[str, list[SourceSheet]]:
    options = defaultdict(list)
    for key, ledger in config.items():
        if not isinstance(ledger, dict) or not isinstance(ledger.get("sheets", []), list):
            continue
        for block in ledger.get("sheets", []):
            if isinstance(block, dict):
                source = SourceSheet(_title(key, block), str(ledger.get("metric") or ""), block)
                options[source.name.casefold()].append(source)
    return options


def plan_composition(block: dict, available: dict, routed: set[str]) -> Composition:
    options = block.get("compose")
    if not isinstance(options, dict) or set(options) != {"sources", "duplicates"}:
        raise ValueError("合并配置需要工作表来源及重行策略")
    names = options["sources"]
    if (not isinstance(names, list) or not 2 <= len(names) <= MAX_COMPOSE_SOURCES
            or any(not isinstance(name, str) or not name.strip() for name in names)
            or len({name.casefold() for name in names}) != len(names)):
        raise ValueError(f"请选择 2 至 {MAX_COMPOSE_SOURCES} 张不同的工作表")
    if options["duplicates"] not in ("keep", "exact"):
        raise ValueError("请选择保留重行或按整行去重")
    target = block.get("sheet_name")
    if (not isinstance(target, str) or not target or target != target.strip()
            or len(target.encode("utf-16-le", errors="surrogatepass")) > 62
            or _BANNED.search(target) or _RESERVED.search(target)):
        raise ValueError("合并工作表名无效，最多 31 个字符，不得使用目录或续表保留名称")
    choices = available.get(target.casefold(), [])
    if len(choices) != 1 or choices[0].block is not block or target.casefold() in routed:
        raise ValueError(f"合并工作表「{target}」与现有工作表或正文追加目标重名")
    selected = _columns(block)
    if len(selected) > MAX_COMPOSE_COLUMNS or len(set(selected.values())) != len(selected) or set(selected.values()) & set(TRACE_HEADERS):
        raise ValueError("共同列需使用不重复的列名，不能占用来源列或超出 100 列")
    sources = []
    for name in names:
        options = available.get(name.casefold(), [])
        if len(options) != 1 or options[0].name != name:
            raise ValueError(f"找不到唯一指定的来源工作表「{name}」，未猜测或换用其他表")
        source = options[0]
        if name.casefold() in routed:
            raise ValueError(f"来源工作表「{name}」有正文追加段，不能当作一个普通结果集")
        if (source.block is block or not source.metric or not source.block.get("rows")
                or source.block.get("nested") or "compose" in source.block or "group_by" in source.block
                or str(source.block["rows"]).strip() == COMPOSE_ROW_KEY):
            raise ValueError(f"来源工作表「{name}」不是普通的独立工作表，不能合并")
        try:
            missing = selected.keys() - _columns(source.block).keys()
        except ValueError as exc:
            raise ValueError(f"来源工作表「{name}」：{exc}") from exc
        if missing:
            raise ValueError(f"来源工作表「{name}」缺少共同字段：{'、'.join(sorted(missing))}")
        sources.append(source)
    for key in selected:
        declarations = [next(column for column in source.block["columns"] if column["key"] == key)
                        for source in sources]
        for name in ("unit", "format", "suffix"):
            values = {value.strip() for column in declarations
                      if isinstance(value := (column["number_display"].get("suffix")
                                                if name == "suffix" and isinstance(column.get("number_display"), dict)
                                                else column.get(name)), str) and value.strip()}
            if len(values) > 1:
                locations = "、".join(f"「{source.name}」" for source in sources)
                raise ValueError(f"共同字段「{key}」在来源 {locations} 中声明了不同的单位或格式，请先核对口径")
    return Composition(sources, list(selected), list(selected.values()), block["compose"]["duplicates"] == "exact")


def resolve_composition(block: dict, available: dict, routed: set[str]) -> Composition | None:
    """Recognize the synthetic target only after resolving a real composition."""
    if "compose" in block:
        return plan_composition(block, available, routed)
    if str(block.get("rows") or "").strip() == COMPOSE_ROW_KEY:
        name = block.get("sheet_name") or block.get("title") or "未命名"
        raise ValueError(f"工作表「{name}」的 {COMPOSE_ROW_KEY} 仅用于已配置来源的合并工作表")
    return None


def validate_composition_sources(plan: Composition, definitions: dict) -> None:
    from terminator.analysis.metrics.result_contract import unavailable_duplicate_path

    for source in plan.sources:
        if source.metric not in definitions:
            raise ValueError(f"来源工作表「{source.name}」的指标「{source.metric}」不存在")
        block = source.block
        rows = str(block["rows"]).strip()
        values = block.get("value")
        fields = [*values] if isinstance(values, list) else [values]
        fields.extend(block.get(key) for key in ("label", "group", "row_key", "col_key"))
        fields.extend(column["key"] for column in block["columns"])
        fields.extend(rule.get("key") for key in ("row_filter", "table_order")
                      if isinstance(rule := block.get(key), dict))
        for path in (rows, *(f"{rows}.{key}" for key in fields if isinstance(key, str) and key)):
            if hint := unavailable_duplicate_path(definitions[source.metric], path):
                raise ValueError(f"来源工作表「{source.name}」的指标「{source.metric}」未计算「{path}」；{hint}")


def validate_compositions(config: dict, routed: set[str], definitions: dict | None = None) -> None:
    available = workbook_sources(config)
    for choices in available.values():
        for source in choices:
            plan = resolve_composition(source.block, available, routed)
            if plan is not None and definitions is not None:
                validate_composition_sources(plan, definitions)


def composed_rows(block: dict, plan: Composition,
                  get_result: Callable[[str], dict],
                  project: Callable[[dict, dict, SheetAudit], tuple[list[str], list[list[Any]]]],
                  audit: SheetAudit) -> tuple[list[str], list[list[Any]]]:
    from terminator.analysis.metrics.result_contract import composition_coverage

    values: list[list[Any]] = []
    all_sources: list[tuple[list[str], int]] = []
    row_ids: dict[tuple, int] = {}
    count = 0
    for source in plan.sources:
        data = get_result(source.metric)
        row_set = str(source.block["rows"]).strip()
        coverage = composition_coverage(data, row_set)
        if not data or coverage == "unavailable" or data.get("sample") or data.get("mock"):
            raise ValueError(f"来源工作表「{source.name}」没有完整可用或已授权的指标结果，未生成合并表")
        states = data.get("rowset_coverage") or {}
        # The public legacy similarity summary predates per-rowset receipts:
        # only its own status is relevant, not a sibling display/sampling cap.
        similar = data.get("similar_review") if row_set.startswith("similar_") else None
        if (coverage == "limited" or states.get(row_set) == "unknown" or data.get("status") == "unknown"
                or isinstance(similar, dict) and similar.get("status") == "partial"):
            raise ValueError(f"来源工作表「{source.name}」的「{row_set}」只返回部分／未知范围，未生成合并表")
        if table_cell(data, row_set) is None:
            raise ValueError(f"来源工作表「{source.name}」找不到指定行集，不使用其他行集替代")
        scope = SheetAudit(source.name, source.metric)
        track_missing(data, scope)
        fields, rendered = project(data, source.block, scope)
        if len(set(fields)) != len(fields) or any(key not in fields for key in plan.keys):
            raise ValueError(f"来源工作表「{source.name}」的实际字段发生变化，不能再按保存的字段合并")
        positions = [fields.index(key) for key in plan.keys]
        count += len(rendered)
        if count > MAX_COMPOSE_ROWS:
            raise ValueError(f"合并来源合计超过 {MAX_COMPOSE_ROWS} 行；请调整来源范围，未截掉任何行")
        if not rendered:
            audit.note(f"{source.name}：来源结果合法为空")
        for note in scope.notes:
            audit.note(f"{source.name}：{note}")
        for row in rendered:
            if len(row) != len(fields):
                raise ValueError(f"来源工作表「{source.name}」的列与字段不一致，未生成合并表")
            data_values = [row[pos] for pos in positions]
            if any(type(value) is float and not math.isfinite(value) for value in data_values):
                raise ValueError(f"来源工作表「{source.name}」存在不可写入的非有限数值")
            key = tuple((type(value), value) for value in data_values) if plan.exact else None
            i = row_ids.get(key) if key is not None else None
            if i is None:
                if key is not None:
                    row_ids[key] = len(values)
                values.append(data_values)
                all_sources.append(([source.name], 1))
            else:
                names, records = all_sources[i]
                if source.name not in names:
                    names.append(source.name)
                all_sources[i] = (names, records + 1)
    audit.source = "、".join(source.name for source in plan.sources)
    audit.limit_note = (
        "按各来源工作表的导出范围；按字段值和类型整行去重" if plan.exact
        else "按各来源工作表的导出范围；保留重行"
    )
    audit.available = count
    if len(values) < count:
        audit.note(f"归并 {count - len(values)} 条重复记录")
    for row, (names, records) in zip(values, all_sources, strict=True):
        row.extend(("、".join(names), records))
    capacity = page_row_limit(block)
    if len(values) > capacity:
        audit.note(f"将分成 {data_pages(len(values), capacity)} 张连续工作表，每张最多 {capacity} 行")
    return [*plan.labels, *TRACE_HEADERS], values
