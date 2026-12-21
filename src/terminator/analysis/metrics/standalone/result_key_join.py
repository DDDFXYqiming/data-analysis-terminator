"""Align declared, complete metric row sets without querying either source again."""
from __future__ import annotations

from dataclasses import dataclass
from functools import cmp_to_key
from math import isfinite
import json
import re

from terminator.data.link_sources import key_of

TYPE = "result_key_join"
ROLES = ("left", "right")
STATE = "join_state"
MAX_ROWS = 100_000
MAX_COLUMNS = 20
_IDENT = re.compile(r"[A-Za-z][A-Za-z0-9_-]{0,79}\Z")
_RESERVED = {"constructor", "prototype", "__proto__", STATE}
_MEASURES = {"integer", "number"}


@dataclass(frozen=True)
class Side:
    row_set: str
    keys: tuple[str, ...]
    columns: tuple[tuple[str, str], ...]


@dataclass(frozen=True)
class Join:
    keys: tuple[str, ...]
    sides: dict[str, Side]
    mode: str
    sort: str
    direction: str


def _field(value):
    return (isinstance(value, str) and bool(value) and len(value) <= 160 and value == value.strip()
            and value.isprintable() and not value.startswith("_") and value not in _RESERVED
            and not any(c in value for c in ".[]=\t\r\n"))


def _alias(value):
    return isinstance(value, str) and bool(_IDENT.fullmatch(value)) and value not in _RESERVED


def _list(raw, check, label, *, low=1, high=4):
    if not isinstance(raw, list) or not low <= len(raw) <= high or not all(check(v) for v in raw):
        raise ValueError(f"{label}须提供 {low}–{high} 个有效字段")
    if len(set(raw)) != len(raw):
        raise ValueError(f"{label}不能重复")
    return tuple(raw)


def parse(params):
    output_keys = _list(params.get("join_keys"), _alias, "输出键")
    seen = set(output_keys)
    sources = {}
    for role, label in zip(ROLES, ("左表", "右表"), strict=True):
        rows = params.get(f"join_{role}_rows")
        if not _field(rows):
            raise ValueError(f"{label}必须选择一个公开行集")
        keys = _list(params.get(f"join_{role}_keys"), _field, f"{label}键")
        if len(keys) != len(output_keys):
            raise ValueError(f"{label}键数必须和输出键一致")
        raw = _list(params.get(f"join_{role}_columns"), lambda x: isinstance(x, str) and x.count("=") == 1,
                    f"{label}度量", high=MAX_COLUMNS)
        columns = []
        for mapping in raw:
            column, alias = mapping.split("=")
            if not _field(column) or not _alias(alias) or alias in seen:
                raise ValueError(f"{label}列映射须使用独立的字段名和不重复的输出列 ID")
            seen.add(alias)
            columns.append((column, alias))
        if len({column for column, _ in columns}) != len(columns):
            raise ValueError(f"{label}不能多次选择同一度量")
        sources[role] = Side(rows, keys, tuple(columns))
    mode = params.get("join_mode", "left")
    sort = params.get("join_sort") or ""
    direction = params.get("join_direction", "asc")
    if mode not in ("left", "full") or sort not in {*seen, ""} or direction not in ("asc", "desc"):
        raise ValueError("请设置有效的连接方式和排序列")
    return Join(output_keys, sources, mode, sort, direction)


def declared_output(params, result=None):
    from ..result_contract import column

    config = parse(params)
    units = (result or {}).get("units") or {}
    columns = {key: column("scalar", nullable=True, group=True) for key in config.keys}
    columns.update({alias: column("number", units.get(alias, ""), nullable=True)
                    for side in config.sides.values() for _, alias in side.columns})
    return columns


def check_binding(item, definitions):
    from ..result_contract import composition_fields, describe

    config = parse(item)
    inputs = item.get("inputs")
    if (not isinstance(inputs, dict) or set(inputs) != set(ROLES)
            or any(not isinstance(v, str) or v == item.get("id") or v not in definitions for v in inputs.values())):
        raise ValueError("复合键关联需要已保存的左右上游，且不能引用自身")
    if inputs["left"] == inputs["right"] and config.sides["left"].row_set == config.sides["right"].row_set:
        raise ValueError("左右不能绑定同一指标的同一行集")
    for role, label in zip(ROLES, ("左表", "右表"), strict=True):
        source = definitions[inputs[role]]
        side = config.sides[role]
        schema = describe(source["module"], source)
        if side.row_set not in schema.get("composableRowSets", ()):
            raise ValueError(f"{label}「{inputs[role]}」未公开可关联行集「{side.row_set}」")
        fields = composition_fields(schema, side.row_set)
        grain = {k for k, s in fields.items() if s.get("group")}
        if not grain or set(side.keys) != grain:
            raise ValueError(f"{label}「{inputs[role]} / {side.row_set}」必须使用公开完整粒度：{'、'.join(sorted(grain)) or '没有可用键'}")
        if any(fields.get(col, {}).get("type") not in _MEASURES for col, _ in side.columns):
            raise ValueError(f"{label}「{inputs[role]} / {side.row_set}」仅可选择已公开的数值列")


def mark_native_exact(definition, result, exact):
    """Only the executor can supply a trusted total from an exhausted reader."""
    from ..result_contract import composition_coverage, composition_fields, describe
    from .duration_distribution import EDGES, ROWS, Spec, matches_exact_scan

    if (definition.module != "elapsed_duration_audit" or not isinstance(result, dict)
            or type(exact) is not int or exact < 0 or result.get("status") in ("unknown", "cancelled")
            or result.get("sample") or result.get("mock")):
        return result
    original = result.get("rowset_coverage", {})
    if not isinstance(original, dict):
        return result
    coverage = original.copy()
    units = result.get("_join_units") or {}

    def needs_evidence(rows):
        return rows not in coverage and composition_coverage(result, rows) == "unknown"

    quality = "quality_detail_rows"
    if needs_evidence(quality):
        fields = composition_fields(describe(definition.module, definition.params), quality)
        records = result.get(quality)
        if (fields and isinstance(records, list)
                and all(isinstance(x, dict) and type(x.get("count")) is int and x["count"] >= 0 for x in records)
                and sum(x["count"] for x in records) == exact):
            coverage[quality] = "complete"
            units = {**units, quality: {key: col["unit"] for key, col in fields.items() if col.get("unit")}}

    if EDGES in definition.params and needs_evidence(ROWS):
        if matches_exact_scan(Spec.parse(definition.params), result.get(ROWS), exact):
            coverage[ROWS] = "complete"
        else:
            # A failed proof for one projection must not certify or invalidate its sibling.
            coverage[ROWS] = "unknown"

    if coverage == original:
        return result
    return {**result, "rowset_coverage": coverage, **({"_join_units": units} if units else {})}


def _numeric(value):
    return type(value) is int or type(value) is float and isfinite(value)


def _order_value(value):
    if value is None:
        return ("", "")
    return (type(value).__name__, value)


def _source(result, spec, label):
    from ..result_contract import composition_coverage

    state = composition_coverage(result, spec.row_set)
    if state == "unavailable":
        raise ValueError(f"{label}未取得可用或授权的上游结果")
    if state == "limited":
        raise ValueError(f"{label}「{spec.row_set}」只返回部分或近似结果，不能关联")
    if state != "complete":
        raise ValueError(f"{label}「{spec.row_set}」没有全量证据，不能当作完整结果")
    rows = result.get(spec.row_set)
    if not isinstance(rows, list):
        raise ValueError(f"{label}缺少实际行集「{spec.row_set}」")
    if len(rows) > MAX_ROWS:
        raise ValueError(f"{label}行集超过 {MAX_ROWS:,} 行，请先缩小统计范围")
    selected = {key for key, _ in spec.columns} | set(spec.keys)
    found, blank = {}, []
    for n, row in enumerate(rows, 1):
        if not isinstance(row, dict) or not selected <= row.keys():
            raise ValueError(f"{label}「{spec.row_set}」第 {n} 行缺少已绑定的列或格式不符")
        k = key_of(row, spec.keys)
        if any(row[name] is not None and type(row[name]) not in (str, bool) and not _numeric(row[name]) for name in spec.keys):
            raise ValueError(f"{label}「{spec.row_set}」第 {n} 行存在非标量关联键")
        if any(row[key] is not None and not _numeric(row[key]) for key, _ in spec.columns):
            raise ValueError(f"{label}「{spec.row_set}」第 {n} 行的已选度量不是数值")
        if k is None:
            blank.append((tuple(row[key] for key in spec.keys), row))
            continue
        identity = tuple(_order_value(v) for v in k)
        if identity in found:
            raise ValueError(f"{label}「{spec.row_set}」复合键重复，源第 {found[identity][0]} 和 {n} 行；未合并任何行")
        found[identity] = (n, k, row)
    return found, blank


def _sort_rows(rows, config):
    if not config.sort:
        return rows

    def compare(a, b):
        x, y = a[config.sort], b[config.sort]
        if x is None or y is None:
            return int(x is None) - int(y is None)
        if _numeric(x) and _numeric(y):
            rel = (x > y) - (x < y)
        else:
            x, y = _order_value(x), _order_value(y)
            rel = (x > y) - (x < y)
        return -rel if config.direction == "desc" else rel

    return sorted(rows, key=cmp_to_key(compare))


def align(config, inputs, input_ids=None):
    labels = {"left": "左表", "right": "右表"}
    sources = {}
    units = {}
    for role, side in config.sides.items():
        result = inputs.get(role)
        label = labels[role] + (f"「{input_ids[role]}」" if input_ids else "")
        sources[role] = _source(result, side, label)
        provenance = (result.get("_join_units") or {}).get(side.row_set) or result.get("units") or {}
        units.update({alias: provenance[col] for col, alias in side.columns
                      if isinstance(provenance.get(col), str) and len(provenance[col]) <= 80 and provenance[col]})
    left, left_blanks = sources["left"]
    right, right_blanks = sources["right"]
    keys = left.keys() | right.keys() if config.mode == "full" else left.keys()
    if len(keys) + len(left_blanks) + (len(right_blanks) if config.mode == "full" else 0) > MAX_ROWS:
        raise ValueError(f"关联结果超过 {MAX_ROWS:,} 行；未截断交付")

    def emit(key, left_row, right_row, state):
        result = dict(zip(config.keys, key, strict=True))
        for role, row in zip(ROLES, (left_row, right_row), strict=True):
            result.update({target: row.get(source) if row is not None else None
                           for source, target in config.sides[role].columns})
        return {**result, STATE: state}

    rows = []
    for identity in sorted(keys):
        l = left.get(identity)
        r = right.get(identity)
        rows.append(emit((l or r)[1], l[2] if l else None, r[2] if r else None,
                         "matched" if l and r else "left_only" if l else "right_only"))
    for key, row in left_blanks:
        rows.append(emit(key, row, None, "left_empty_key"))
    if config.mode == "full":
        for key, row in right_blanks:
            rows.append(emit(key, None, row, "right_empty_key"))
    meta = {"matched": len(left.keys() & right.keys()), "leftOnly": len(left.keys() - right.keys()),
            "rightOnly": len(right.keys() - left.keys()), "leftEmpty": len(left_blanks), "rightEmpty": len(right_blanks)}
    return {"rows": _sort_rows(rows, config), "complete": True, "status": "ok" if rows else "empty",
            "rowset_coverage": {"rows": "complete"}, "units": units, "joinCounts": meta,
            # Scalar capability, not a selectable/exportable result row set.
            "_join_view": json.dumps({"keys": config.keys, "rowCount": len(rows),
                                      "measures": [target for side in config.sides.values()
                                                                        for _, target in side.columns]}),
            "scope": "仅当前两个已核完整性的返回行集；未匹配与空键留空，不填零、不计算或合计上游值。"}


class Module:
    module = TYPE
    PARAM_SCHEMA = {
        **{f"join_{role}_rows": {"type": "string", "desc": f"{label}公开行集", "required": True}
           for role, label in zip(ROLES, ("左表", "右表"), strict=True)},
        **{f"join_{role}_{selector}": {"type": "array", "itemType": "string", "desc": f"{label}{display}", "required": True}
           for role, label in zip(ROLES, ("左表", "右表"), strict=True)
           for selector, display in (("keys", "关联键"), ("columns", "度量映射"))},
        "join_keys": {"type": "array", "itemType": "string", "desc": "输出键", "required": True},
        "join_mode": {"type": "enum", "options": ["left", "full"], "desc": "连接方式", "default": "left"},
        "join_sort": {"type": "string", "desc": "输出排序列"},
        "join_direction": {"type": "enum", "options": ["asc", "desc"], "desc": "排序方向", "default": "asc"},
    }
    PARAM_KEYS = tuple(PARAM_SCHEMA)

    def build_query(self, definition, context):
        return None

    def normalize(self, definition, response, context):
        return align(parse(definition.params), context.get("metric_inputs") or {}, definition.inputs)
