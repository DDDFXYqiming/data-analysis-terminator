"""Portable contributions over exact, additive, grouped results."""
from __future__ import annotations

from collections import defaultdict
from decimal import Decimal, InvalidOperation, localcontext
from typing import Any

from terminator.analysis.metrics.standalone import contribution_windows as windows
from terminator.analysis.portable import AnalysisSpec, Condition, Dimension, Measure

D0 = Decimal(0)


def decimal(value: Any) -> Decimal | None:
    if type(value) not in (str, int, float, Decimal) or not str(value).strip():
        return None
    try:
        d = Decimal(str(value))
    except InvalidOperation:
        return None
    return d if d.is_finite() and abs(d) <= Decimal("1e28") else None


def numeric(d: Decimal | None) -> float | int | None:
    return None if d is None else int(d) if d == d.to_integral_value() else float(d)


def ratio(value: Decimal, denominator: Decimal) -> float | None:
    return float(value * 100 / denominator) if denominator else None


def source_rows(data: dict, prefer: str) -> tuple[list[dict], bool]:
    rows = data.get(prefer)
    if rows is None:
        rows = data.get("items" if prefer == "rows" else "rows")
    incomplete = (data.get("complete") is False or bool(data.get("truncated")) or
                  bool(data.get("approximate")) or bool(data.get("rows_omitted")) or bool(data.get("errors")) or
                  (isinstance(rows, list) and type(data.get("group_count")) is int and data["group_count"] > len(rows)))
    if not isinstance(rows, list) or any(not isinstance(x, dict) for x in rows):
        return [], True
    return rows, incomplete


def cap(params: dict) -> int | None:
    n = params.get("top_n")
    if n is None:
        return None
    if type(n) is not int or not 1 <= n <= 100_000:
        raise ValueError("展示前 N 必须是 1 至 100000 的整数")
    return n


def exact(params: dict, fields: tuple[str, ...]) -> tuple[str, ...]:
    out = tuple(params.get(k) for k in fields)
    if any(not isinstance(v, str) or not v or v != v.strip() for v in out):
        raise ValueError("请选择有效的分类与数值字段")
    if len(set(out)) != len(out):
        raise ValueError("分类与数值字段不能重复")
    return out


def blank(status, reason=None, **kwargs):
    return dict(rows=[],status=status,reason=reason,complete=False,**kwargs)


def docs(kind, desc, required=False, **kw):
    return dict(type=kind, desc=desc, required=required, **kw)


class ContributionChange:
    module = "directional_contribution"
    EXACT_RESULT_VALUES = True
    PARAM_SCHEMA = {
        "group_field": docs("string", "分组字段", True),
        "before_field": docs("string", "上期数值字段", True),
        "after_field": docs("string", "本期数值字段", True),
        "top_n": docs("integer", "展示前 N 项，完整版仍参与计算"),
        **windows.WINDOW_PARAMS,
    }
    PARAM_KEYS = tuple(PARAM_SCHEMA)

    def build_analysis(self, definition):
        if windows.configured(definition.params, definition.inputs):
            windows.configuration(definition.params, definition.inputs)
            return None
        if definition.inputs:
            if set(definition.inputs) != {"source"} or set(definition.params) & {"group_field","before_field","after_field"}:
                raise ValueError("沿用两期分解时只绑定 source，不再绑定原表字段")
            return None
        k, a, b = exact(definition.params, ("group_field","before_field","after_field"))
        return AnalysisSpec(dimensions=[Dimension(key="group",field=k)], measures=[
            Measure(key="before",op="sum",field=a,precision=8), Measure(key="after",op="sum",field=b,precision=8)
        ])

    def build_query(self, definition, context):
        return None

    def normalize(self, definition, response, context):
        inputs = context.get("metric_inputs") or {}
        with localcontext() as ctx:
            ctx.prec = 60
            if windows.configured(definition.params, definition.inputs):
                spec = windows.configuration(definition.params, definition.inputs)
                return windows.compare(inputs, spec, cap(definition.params))
            source = inputs.get("source") if definition.inputs else response
            return directional(source, cap(definition.params))


def directional(source, top_n=None):
    source = source or {}
    rows, incomplete = source_rows(source, "rows")
    if incomplete:
        return blank("incomplete","来源缺失、截断或近似，不能计算全量贡献")
    if upstream_measures := source.get("measures"):
        kinds = {m["key"]:m["op"] for m in upstream_measures}
        if not all(kinds.get(k) in {"sum","count"} for k in ("before","after")):
            return blank("invalid","两期分解必须提供可加的 before 与 after")
    by: dict[tuple[type,Any], tuple[Decimal|None,Decimal|None]] = {}
    for row in rows:
        if not {"group","before","after"} <= row.keys():
            return blank("invalid","两期分解需要 group、before 和 after")
        group = row["group"]
        if type(group) not in (str,int,float,bool,type(None)):
            return blank("invalid","分组键不是有效标量")
        before, after = (decimal(row.get(x)) for x in ("before","after"))
        if ((row["before"] is not None and before is None) or (row["after"] is not None and after is None)):
            return blank("invalid","两期分解含无效数值")
        if row.get("state") == "added":
            before = None
        elif row.get("state") == "removed":
            after = None
        if before is None and after is None:
            continue
        key = (type(group), group)
        prev1, prev2 = by.get(key,(None,None))
        a, b = ((old or D0)+(new or D0) if old is not None or new is not None else None
                for old,new in ((prev1,before),(prev2,after)))
        by[key] = a,b
    prepared = [(k[1],a,b,(b or D0)-(a or D0)) for k,(a,b) in by.items()]
    prepared.sort(key=lambda row: (-abs(row[3]),str(row[0]),str(type(row[0]))))
    before_total = sum((a or D0 for _,a,_,_ in prepared),D0)
    after_total = sum((b or D0 for _,_,b,_ in prepared),D0)
    def sums(xs):
        inc = sum((d for *_,d in xs if d>0),D0)
        dec = sum((-d for *_,d in xs if d<0),D0)
        return inc,dec
    inc,dec = sums(prepared)
    shown,remaining=prepared[:top_n],prepared[top_n:] if top_n is not None else []
    rest_inc,rest_dec = sums(remaining)
    result = [dict(group=g,before=numeric(a or D0),after=numeric(b or D0),delta=numeric(d),
                   state="added" if a is None else "removed" if b is None else "kept",
                   increase_pct=ratio(d,inc) if d>0 else None,decrease_pct=ratio(-d,dec) if d<0 else None)
              for g,a,b,d in shown]
    if remaining:
        result.append(dict(group="其余组（合计）",
                           before=numeric(sum((a or D0 for _,a,_,_ in remaining),D0)),
                           after=numeric(sum((b or D0 for _,_,b,_ in remaining),D0)),
                           delta=numeric(rest_inc-rest_dec),state="remainder",increase_pct=ratio(rest_inc,inc),
                           decrease_pct=ratio(rest_dec,dec),increase=numeric(rest_inc),decrease=numeric(rest_dec)))
    return dict(rows=result,status="ok" if prepared else "empty",reason=None if prepared else "没有可用于比较的分组",
                complete=True,before_total=numeric(before_total),after_total=numeric(after_total),delta_total=numeric(inc-dec),
                increase=numeric(inc),decrease=numeric(dec),group_count=len(prepared),rows_omitted=len(remaining),
                remainder_increase=numeric(rest_inc),remainder_decrease=numeric(rest_dec),remainder_net=numeric(rest_inc-rest_dec))


class CoverageContribution:
    module = "cumulative_contribution"
    EXACT_RESULT_VALUES = True
    PARAM_SCHEMA = {
        "category_field": docs("string", "分类字段", True),
        "weight_field": docs("string", "非负贡献值字段", True),
        "coverage_pct": docs("number", "目标覆盖百分比 0–100", True, default=80),
        "boundary": docs("enum", "同值边界规则", True, default="first",options=["first","include_ties"]),
        "top_n": docs("integer", "展示前 N 项，完整分母与目标集合不变"),
    }
    PARAM_KEYS = tuple(PARAM_SCHEMA)

    def build_analysis(self, definition):
        if definition.inputs:
            if set(definition.inputs)!={"source"} or set(definition.params)&{"category_field","weight_field"}:
                raise ValueError("沿用上游分类结果时只绑定 source，不再绑定原表字段")
            return None
        k,v=exact(definition.params,("category_field","weight_field"))
        return AnalysisSpec(dimensions=[Dimension(key="category",field=k)], measures=[
            Measure(key="weight",op="sum",field=v,precision=8),
            Measure(key="negative_count",op="count",where=[Condition(field=v,op="lt",value=0)]),
            Measure(key="missing_count",op="missing",field=v)
        ])

    def build_query(self,definition,context):
        return None

    def normalize(self,definition,response,context):
        p=definition.params
        target=decimal(p.get("coverage_pct",80))
        boundary=p.get("boundary","first")
        if target is None or not D0<=target<=100 or boundary not in {"first","include_ties"}:
            raise ValueError("覆盖百分比必须是 0–100，并选择有效的同值边界规则")
        upstream=(context.get("metric_inputs") or {}).get("source")
        with localcontext() as ctx:
            ctx.prec = 60
            return coverage(upstream if definition.inputs else response,target,boundary,cap(p))


def coverage(source,target,boundary,top_n=None):
    source=source or {}
    rows,incomplete=source_rows(source,"items")
    if incomplete:
        return blank("incomplete","来源缺失、截断或近似，不能把可见榜单当作全量")
    if measures:=source.get("measures"):
        w=next((m for m in measures if m["key"] in {"weight","count"}),None)
        if not w or w["op"] not in {"count","sum"} or len(source.get("dimensions",[]))!=1:
            return blank("invalid","累计贡献只接收一列分类和可加的 weight 或 count")
        if w["op"]=="sum" and not all("negative_count" in row for row in rows):
            return blank("invalid","上游和可能抵消负数，请提供 negative_count 或使用原始数据入口")
    by=defaultdict(Decimal)
    missing=negative=0
    for r in rows:
        key=r.get("category",r.get("key"))
        weight=decimal(r.get("weight",r.get("count")))
        if type(key) not in (str,int,float,bool,type(None)):
            return blank("invalid","分类键不是有效标量")
        n=r.get("negative_count",0)
        missing_n=r.get("missing_count",0)
        if type(n) is not int or n<0 or type(missing_n) is not int or missing_n<0:
            return blank("invalid","非法的负贡献/缺失计数")
        negative+=n or int(weight is not None and weight<0)
        missing+=missing_n or int(weight is None)
        if key is None or key=="" or weight is None:
            if weight is not None:
                missing+=1
            continue
        by[(type(key),key)]+=weight
    if negative:
        return blank("negative_weight",f"发现 {negative} 条负贡献，未计算覆盖率",negative_count=negative,missing_count=missing)
    values=sorted(((k[1],v) for k,v in by.items()),key=lambda p:(-p[1],str(p[0]),str(type(p[0]))))
    weight_total=sum((v for _,v in values),D0)
    cumul=D0
    out=[]
    target_met=False
    cutoff_weight=None
    first_at=None
    covered=D0
    categories=0
    for i,(key,weight) in enumerate(values,1):
        cumul+=weight
        chosen=bool(weight_total and target and (not target_met or boundary=="include_ties" and weight==cutoff_weight))
        if chosen:
            covered+=weight
            categories+=1
        first=bool(weight_total and target and not target_met and cumul*100>=target*weight_total)
        if first:
            first_at=i
            cutoff_weight=weight
            target_met=True
        out.append(dict(key=key,count=numeric(weight),share_pct=ratio(weight,weight_total),
                        cumulative_weight=numeric(cumul),cumulative_pct=ratio(cumul,weight_total),
                        selected=chosen,first_at_threshold=first))
    return dict(rows=out[:top_n],status="ok" if weight_total else "zero_total",
                reason=None if weight_total else "有效贡献总量为零，累计比例不可算",
                complete=True,total_weight=numeric(weight_total),covered_weight=numeric(covered),
                covered_pct=ratio(covered,weight_total),target_pct=numeric(target),target_group_count=categories,
                first_at=first_at,target_in_visible=first_at is not None and (top_n is None or first_at<=top_n),
                missing_count=missing,negative_count=0,rows_omitted=len(out[top_n:]) if top_n is not None else 0)
