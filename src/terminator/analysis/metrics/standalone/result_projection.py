"""A stable, read-only projection of two columns from a saved upstream result."""
from __future__ import annotations

from math import isfinite

from ..result_contract import describe, names

ROW_SETS = frozenset({"rows","items","buckets","points","detail_rows","summary_rows","series_rows","groupRows","branchRows","auditRows"})


class Module:
    module="result_projection"
    PARAM_SCHEMA={
        "key_name": {"type": "string", "desc": "输出标签列名"},
        "value_name": {"type": "string", "desc": "输出数值列名"},
        "row_set":{"type":"string","required":True,"desc":"上游结果行集"},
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
    if fields is None:
        raise ValueError(f"row_set 缺少行集「{row_set}」")
    for param, col in (("key_column", k), ("value_column", v)):
        if col not in fields:
            raise ValueError(f"{param} 缺少路径 {row_set}[].{col}")
    if fields[v]["type"] not in {"number", "integer", "scalar"}:
        raise ValueError(f"value_column 路径 {row_set}[].{v} 不是数值")
