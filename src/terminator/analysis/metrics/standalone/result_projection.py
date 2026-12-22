"""Read-only projection of saved upstream results, with legacy two-column compatibility."""
from __future__ import annotations

import json
from math import fsum, isfinite

from ..result_contract import composition_coverage, composition_fields, describe, names

MAX_ROLLUP_ROWS = 200_000

ROW_SETS = frozenset({"rows","items","buckets","points","detail_rows","summary_rows","series_rows","groupRows","branchRows","auditRows"})


class Module:
    module="result_projection"
    PARAM_SCHEMA={
        "key_name": {"type": "string", "desc": "输出标签列名"},
        "value_name": {"type": "string", "desc": "输出数值列名"},
        "row_set":{"type":"string","required":True,"desc":"上游结果行集"},
        "projection_columns":{"type":"array","itemType":"object","desc":"按明确上游契约选择的列",
                              "formOmit":"由已声明多列投影面板选择"},
        "projection_rollup":{"type":"string","desc":"可选：完整声明投影的父级汇总 JSON（group_by、measures；仅 sum/max）"},
        "key_column":{"type":"string","required":True,"desc":"标签列"},
        "value_column":{"type":"string","required":True,"desc":"数值列"},
    }
    PARAM_KEYS=tuple(PARAM_SCHEMA)

    def build_query(self, definition, context):
        return None

    def normalize(self, definition, response, context):
        if set(definition.inputs)!={"source"}:
            raise ValueError("结果投影需要绑定一个保存过的上游指标 source")
        p=definition.params
        source=(context.get("metric_inputs") or {}).get("source") or {}
        if "projection_columns" in p:
            columns, source_columns = declared_projection(p)
            projected = project_declared(source, p["row_set"], columns, definition.inputs["source"], context,
                                          source_columns=source_columns)
            if "projection_rollup" in p:
                parent, measures = rollup_spec(p, columns)
                return rollup(projected, columns, parent, measures)
            return projected
        if "projection_rollup" in p:
            raise ValueError("父级汇总必须使用声明多列投影")
        return project(source,p.get("row_set"),p.get("key_column"),p.get("value_column"), *names(p))


def project(source,row_set,label,measure,key_name="key",value_name="value"):
    columns = [key_name, value_name]
    if not isinstance(row_set,str) or row_set not in ROW_SETS:
        raise ValueError("请选择有效的上游行集")
    if any(not isinstance(k,str) or not k.strip() or len(k)>160 for k in (label,measure)) or label==measure:
        raise ValueError("请选择不同的标签列和数值列")
    rows=source.get(row_set)
    partial=bool(source.get("approximate") or source.get("truncated") or source.get("rows_omitted") or source.get("complete") is False or row_set in (source.get("truncatedRowSets") or ()))
    def fail(message):
        return dict(rows=[],status="incompatible",reason=message,complete=False,source_row_set=row_set)
    if source.get("_error") or source.get("errors") or source.get("status") == "incompatible":
        return fail("上游指标未取得可用结果，请先检查来源")
    if not isinstance(rows,list) or any(not isinstance(row,dict) for row in rows):
        return fail(f"上游不再提供行集「{row_set}」")
    if not rows:
        return dict(rows=[],columns=columns,status="empty",reason="上游当前没有行，未填造结果",complete=not partial,source_row_set=row_set)
    names={k for row in rows for k in row}
    missing=[k for k in (label,measure) if k not in names]
    if missing:
        return fail("上游行集缺少列："+ "、".join(missing))
    output=[]
    blank_labels=blank_values=0
    for row in rows:
        key,value=row.get(label),row.get(measure)
        if key is not None and type(key) not in (str,int,float,bool):
            return fail(f"标签列「{label}」包含非标量")
        if value is not None and (type(value) not in (int,float) or (type(value) is float and not isfinite(value))):
            return fail(f"数值列「{measure}」不再是数值")
        blank_labels+=int(key is None or key=="")
        blank_values+=int(value is None)
        output.append({key_name:key,value_name:value})
    return dict(rows=output,columns=columns,status="partial" if partial else "ok",complete=not partial,
                reason="上游只返回部分或近似结果，投影仅保留当前行" if partial else None,
                source_row_set=row_set, source_label=label,source_measure=measure,
                blank_labels=blank_labels,blank_values=blank_values)


def check_binding(definition, definitions):
    sid = (definition.get("inputs") or {}).get("source") if isinstance(definition.get("inputs"), dict) else None
    try:
        names(definition)
        _check_source(definition, definitions)
    except ValueError as exc:
        raise ValueError(f"指标 {definition.get('id')} 的 inputs.source → {sid or '未选'}：{exc}") from exc


def _check_source(definition, definitions):
    inputs=definition.get("inputs")
    if not isinstance(inputs,dict) or set(inputs)!={"source"} or not isinstance(inputs["source"],str):
        raise ValueError("结果投影需要选择一个上游指标 source")
    sid=inputs["source"]
    if sid==definition.get("id"):
        raise ValueError("结果投影不能引用自己")
    if sid not in definitions:
        raise ValueError(f"上游指标「{sid}」不存在；如要删除，请先解除下游投影绑定")
    if "projection_columns" in definition:
        return _check_declared(definition, definitions[sid])
    if "projection_rollup" in definition:
        raise ValueError("父级汇总必须使用声明多列投影")
    row_set,k,v=(definition.get(n) for n in ("row_set","key_column","value_column"))
    if not isinstance(row_set,str) or row_set not in ROW_SETS or any(
        not isinstance(x,str) or not x.strip() or len(x)>160 for x in (k,v)
    ) or k==v:
        raise ValueError("请选择有效行集与不同的标签列、数值列")
    source=definitions[sid]
    if source.get("module")=="count_total":
        raise ValueError("上游只提供标量，不返回可投影的行集")
    if source.get("module") == "aggregate" and not source.get("dimensions"):
        raise ValueError("上游只提供标量，不返回可投影的行集")
    shape = describe(source.get("module"), source)
    if shape["status"] != "declared":
        return
    fields = shape["rowSets"].get(row_set)
    if row_set in shape.get("composableRowSets", ()):
        # Later display-only fields (e.g. join status) are not valid even in the old picker.
        fields = composition_fields(shape, row_set)
    if fields is None:
        raise ValueError(f"row_set 缺少行集「{row_set}」")
    for param, col in (("key_column", k), ("value_column", v)):
        if col not in fields:
            raise ValueError(f"{param} 缺少路径 {row_set}[].{col}")
    if fields[v]["type"] not in {"number", "integer", "scalar"}:
        raise ValueError(f"value_column 路径 {row_set}[].{v} 不是数值")


_META = ("type", "unit", "nullable", "group")
_SCALARS = {"integer", "number", "boolean", "string", "scalar"}
_NUMERIC = {"integer", "number"}


def _stable_key(key):
    return (isinstance(key, str) and 0 < len(key) <= 160 and key == key.strip()
            and key.isprintable() and not any(char in key for char in ".[]")
            and not key.startswith("_") and key not in {"constructor", "prototype"})


def parse_projection_submission(value):
    """Keep the existing scalar form transport scoped to one bounded list of column contracts."""
    if not isinstance(value, str) or len(value) > 65536:
        raise ValueError("投影列配置须为不超过 65536 字符的 JSON 文本")

    def unique_object(pairs):
        result = {}
        for key, item in pairs:
            if key in result:
                raise ValueError("投影列配置不能重复使用属性")
            result[key] = item
        return result

    try:
        raw = json.loads(value, object_pairs_hook=unique_object)
    except (json.JSONDecodeError, RecursionError) as exc:
        raise ValueError("投影列配置不是有效的 JSON") from exc
    declared_columns({"projection_columns": raw})
    return raw


def declared_columns(params):
    """Return the stable output contract, not the source-side alias map."""
    cols = declared_projection(params)[0]
    if "projection_rollup" in params:
        group_by, measures = rollup_spec(params, cols)
        return {key: cols[key] for key in (*group_by, *measures)}
    return cols


def _unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("配置不能包含重名属性")
        result[key] = value
    return result


def rollup_spec(params, cols):
    raw = params["projection_rollup"]
    if isinstance(raw, str):
        if len(raw) > 8192:
            raise ValueError("父级汇总 JSON 过长")
        try:
            raw = json.loads(raw, object_pairs_hook=_unique_object)
        except (json.JSONDecodeError, RecursionError) as exc:
            raise ValueError("父级汇总配置必须是有效 JSON") from exc
    if not isinstance(raw, dict) or raw.keys() != {"group_by", "measures"}:
        raise ValueError("父级汇总请选择 group_by 和 measures")
    parent, measures = raw["group_by"], raw["measures"]
    grain = {key for key, spec in cols.items() if spec["group"]}
    numeric = set(cols) - grain
    if (not isinstance(parent, list) or not parent
            or any(not isinstance(k, str) or k not in grain for k in parent) or len(set(parent)) != len(parent)):
        raise ValueError("父级必须选择一组不重复的已声明粒度列")
    if (not isinstance(measures, dict) or set(measures) != numeric
            or any(op not in ("sum", "max") for op in measures.values())):
        raise ValueError("每个已选数值独立配置 sum 或 max，不得跨列混合单位")
    return tuple(parent), measures


def rollup(projected, cols, parent, measures):
    output = (*parent, *measures)
    units = {key: cols[key]["unit"] for key in output if cols[key]["unit"]}
    common = {**projected, "columns": list(output), "units": units}

    def unavailable(reason):
        return {**common, "rows": [], "complete": False, "status": "incompatible",
                "rowset_coverage": {"rows": "unavailable"}, "reason": reason}

    if projected.get("complete") is not True:
        return unavailable(projected.get("reason") or "未证明上游完整，未进行父级汇总")
    rows = projected["rows"]
    if len(rows) > MAX_ROLLUP_ROWS:
        return unavailable("父级汇总行数超过有界预算，未返回部分结果")
    groups = {}
    for row in rows:
        identity = tuple((type(row[key]).__name__, row[key]) for key in parent)
        groups.setdefault(identity, []).append(row)
    out = []
    try:
        for ident, members in sorted(groups.items(), key=lambda item: tuple(
                (kind, str(value)) for kind, value in item[0])):
            row = {key: value for key, (_, value) in zip(parent, ident, strict=True)}
            for key, op in measures.items():
                known = [member[key] for member in members if member[key] is not None]
                if not known or (op == "sum" and len(known) != len(members)):
                    row[key] = None
                elif op == "max":
                    row[key] = max(known)
                else:
                    row[key] = sum(known) if all(type(v) is int for v in known) else fsum(known)
            out.append(row)
    except OverflowError:
        return unavailable("父级数值超出可表示范围，未返回部分结果")
    return {**common, "rows": out, "status": "ok" if out else "empty"}


def declared_projection(params):
    if any(key in params for key in ("key_column", "value_column", "key_name", "value_name")):
        raise ValueError("声明多列和旧两列不能混用")
    raw = params.get("projection_columns")
    if not isinstance(raw, list) or not 2 <= len(raw) <= 32:
        raise ValueError("声明多列请选择 2–32 个公开列")
    cols, sources = {}, {}
    source_keys = set()
    for entry in raw:
        if not isinstance(entry, dict) or set(entry) - {"source_key"} != {"key", *_META}:
            raise ValueError("声明多列须保留来源的列 ID 和类型、单位、缺失与粒度定义")
        key = entry["key"]
        source_key = entry.get("source_key", key)
        if (not _stable_key(key) or key in cols or not _stable_key(source_key) or source_key in source_keys
                or not isinstance(entry["type"], str) or entry["type"] not in _SCALARS):
            raise ValueError("声明多列不能使用重复、内部路径或非公开标量列")
        if (not isinstance(entry["unit"], str) or len(entry["unit"]) > 80
                or type(entry["group"]) is not bool or type(entry["nullable"]) is not bool):
            raise ValueError("声明多列的单位、粒度或缺失定义无效")
        if not entry["group"] and entry["type"] not in _NUMERIC:
            raise ValueError("非粒度列只支持声明的数值度量")
        cols[key] = {name: entry[name] for name in _META}
        source_keys.add(source_key)
        sources[key] = source_key
    if not any(c["group"] for c in cols.values()) or not any(not c["group"] for c in cols.values()):
        raise ValueError("声明多列至少保留一个粒度列和一个数值度量")
    return cols, sources


def _check_declared(definition, source):
    row_set = definition.get("row_set")
    if not _stable_key(row_set):
        raise ValueError("请选择已声明的公开行集")
    cols, sources = declared_projection(definition)
    if "projection_rollup" in definition:
        rollup_spec(definition, cols)
    shape = describe(source.get("module"), source)
    public = composition_fields(shape, row_set) or {}
    declared = shape["rowSets"].get(row_set) or {}
    if not public:
        raise ValueError(f"行集「{row_set}」没有声明可组合的公开列")
    for key, spec in cols.items():
        upstream_key = sources[key]
        if upstream_key not in public:
            raise ValueError(f"列「{upstream_key}」未声明为可公开组合")
        if spec != {name: public[upstream_key].get(name) for name in _META}:
            raise ValueError(f"列「{upstream_key}」的类型、单位、缺失或粒度已变化，请重新预览绑定")
    used = set(sources.values())
    if omitted := [key for key, spec in declared.items() if spec.get("group") and key not in used]:
        raise ValueError("必须保留上游全部粒度键，尚缺：" + "、".join(omitted))


def _scalar_matches(value, spec):
    if value is None:
        return spec["nullable"]
    kind = spec["type"]
    if type(value) is float and not isfinite(value):
        return False
    return ((kind == "scalar" and type(value) in (str, int, float, bool))
            or kind == "integer" and type(value) is int
            or kind == "number" and type(value) in (int, float)
            or kind == "string" and type(value) is str
            or kind == "boolean" and type(value) is bool)


def project_declared(source, row_set, cols, source_id, context, *, source_columns=None):
    binding = {"metric": source_id, "row_set": row_set, "columns": list(cols)}
    prior = source.get("source_scope")
    prior = prior if isinstance(prior, dict) else {}
    scope = {}
    for key in ("engine", "version", "filtered"):
        value = source.get(key, prior.get(key))
        if type(value) in (str, int, bool):
            scope[key] = value
    for key in ("start_date", "end_date"):
        value = context.get(key) or prior.get(key)
        if isinstance(value, str) and value:
            scope[key] = value
    month = context.get("target_month") or (context.get("data_profile") or {}).get("target_month") or prior.get("month")
    if isinstance(month, str) and month:
        scope["month"] = month
    common = {"columns": list(cols), "source_row_set": row_set, "source_binding": binding, "source_scope": scope}

    def failed(reason):
        return {**common, "rows": [], "status": "incompatible", "complete": False,
                "rowset_coverage":{"rows":"unavailable"}, "reason":reason}

    coverage = composition_coverage(source, row_set)
    if coverage == "unavailable":
        return failed("上游结果不可用或未授权，未生成投影")
    rows = source.get(row_set)
    if not isinstance(rows, list) or any(not isinstance(row, dict) for row in rows):
        return failed(f"上游不再提供行集「{row_set}」")
    grain = [key for key, spec in cols.items() if spec["group"]]
    reads = [(key, (source_columns or {}).get(key, key), spec) for key, spec in cols.items()]
    result, seen = [], set()
    for pos, row in enumerate(rows, 1):
        projected = {}
        for key, upstream_key, spec in reads:
            if upstream_key not in row:
                return failed(f"第 {pos} 行缺少已声明列「{upstream_key}」，不能当作空值")
            value = row[upstream_key]
            if not _scalar_matches(value, spec):
                return failed(f"第 {pos} 行列「{upstream_key}」不符合声明的标量类型或缺失规则")
            projected[key] = value
        identity = tuple((type(projected[key]), projected[key]) for key in grain)
        if identity in seen:
            return failed(f"第 {pos} 行的完整粒度重复，不能冒充唯一结果")
        seen.add(identity)
        result.append(projected)
    complete = coverage == "complete"
    reason = {"limited":"上游结果受限，只保留已返回的行",
              "unknown":"上游完整性未知，只保留已观察的行",
              "complete":None}[coverage]
    status = ("ok" if result else "empty") if complete else ("partial" if coverage == "limited" else "unknown")
    units = {key: spec["unit"] for key, spec in cols.items() if spec["unit"]}
    return {**common, "rows":result, "status":status, "complete": None if coverage == "unknown" else complete,
            "rowset_coverage":{"rows":coverage}, "units":units, "reason":reason}
