"""Align two declared monthly grains without reading either source again."""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from fractions import Fraction
from math import isfinite
import re

MODE = "adjacent_periods"
ROWS = "adjacent_rows"
SUMMARY = "adjacent_summary_rows"
_FIELDS = re.compile(r"[a-zA-Z][A-Za-z0-9_-]{0,79}\Z")
_MONTH = re.compile(r"(?!0000)([0-9]{4})-(0[1-9]|1[0-2])\Z")
MAX_ROWS = 100_000
MAX_MONTHS = 120
MAX_NUMBER = 2**53 - 1
COUNTS = ("group_count", "comparable_count", "incomparable_count", "flagged_count")
MEASURES = ("before", "after", "delta")
STATES = {"missing_report": "缺报", "no_receipt": "无回执", "conflict": "回执与事实矛盾",
          "unconfirmed": "不可比", "first_seen": "首次出现", "cleared": "清零",
          "unchanged_zero": "两期已报且为零", "comparable": "正常可比"}
_RESERVED = {*MEASURES, "current_month", "previous_month", "delta_pct", "state", "state_label",
             "before_reporting", "after_reporting", "flagged", "reason", "join_state"}
_LEGACY = {"before", "after", "before_metric", "after_metric", "group_key", "count_key", "group_field", "time_field",
           "before_start", "before_end", "after_start", "after_end", "top_n", "rows", "data", "query"}


def _form(kind, desc, **options):
    return {"type":kind, "desc":desc, "formOmit":"由相邻周期专用绑定面板配置", **options}


PARAMS = {
    MODE: _form("boolean", "多个自然月按复合键连续对齐"),
    "adjacent_keys": _form("array", "事实对象的有序联合键，不含账期", itemType="string"),
    "adjacent_reporting_keys": _form("array", "月度回执覆盖的联合键前缀", itemType="string"),
    "adjacent_period_key": _form("string", "两份上游共用的 YYYY-MM 账期输出列"),
    "adjacent_value": _form("string", "已发布的非负可加量"),
    "adjacent_receipt_count": _form("string", "每组每月的回执行数，必须为一"),
    "adjacent_reported": _form("string", "已报数（1 为已报、0 为缺报）"),
    "adjacent_unit": _form("string", "计量单位（与事实来源声明相同）"),
    "adjacent_threshold_pct": _form("number", "环比绝对值严格超过的百分数，默认 25"),
    "adjacent_flag_first": _form("boolean", "首次出现是否纳入规则，默认纳入"),
}


def enabled(params):
    return bool(params) and params.get(MODE) is True


def _field(value):
    if not isinstance(value, str) or not _FIELDS.fullmatch(value) or value in {"constructor", "prototype", "__proto__"}:
        raise ValueError("请使用已声明的账期、分组与数值列 ID")
    return value


def _fields(raw):
    if not isinstance(raw, list) or not 1 <= len(raw) <= 3:
        raise ValueError("请选择 1–3 个联合组键")
    fields = tuple(_field(x) for x in raw)
    if len(set(fields)) != len(fields) or set(fields) & _RESERVED:
        raise ValueError("联合组键不能重复或与相邻周期输出列重名")
    return fields


def _quantity(value, label):
    if (type(value) not in (int,float) or not 0 <= value <= MAX_NUMBER
            or type(value) is float and not isfinite(value)):
        raise ValueError(f"{label}不是已核非负数值")
    return Fraction(str(value))


@dataclass(frozen=True)
class Plan:
    keys: tuple
    reporting_keys: tuple
    period: str
    value: str
    receipts: str
    reported: str
    unit: str
    threshold: Fraction
    first: bool

    @classmethod
    def parse(cls, params):
        if not enabled(params) or _LEGACY & params.keys() or params.get("scope", "default") != "default":
            raise ValueError("相邻周期只读当前授权方案的两份已保存上游结果，不能混用旧两期、限行或独立查询")
        keys, reporting = (_fields(params.get(name)) for name in ("adjacent_keys", "adjacent_reporting_keys"))
        if keys[:len(reporting)] != reporting:
            raise ValueError("回执范围必须是事实联合键的明确前缀")
        period, value, receipts, reported = (_field(params.get(name)) for name in (
            "adjacent_period_key","adjacent_value","adjacent_receipt_count","adjacent_reported"))
        if (period in keys or value in (*keys,period) or receipts in (*reporting,period)
                or reported in (*reporting,period,receipts)):
            raise ValueError("账期、联合键及各自数值列必须相互独立")
        unit, first = params.get("adjacent_unit"), params.get("adjacent_flag_first",True)
        if (not isinstance(unit,str) or not unit or unit.strip()!=unit or len(unit)>40 or not unit.isprintable()
                or unit in {"%", "％", "百分点"} or type(first) is not bool):
            raise ValueError("请声明相同的非比例计量单位及首次出现规则")
        threshold = _quantity(params.get("adjacent_threshold_pct",25),"环比阈值")
        if threshold > 100_000:
            raise ValueError("环比阈值须在 0–100000% 之间")
        return cls(keys, reporting, period, value, receipts, reported, unit, threshold, first)


def check_binding(item, definitions):
    if not enabled(item):
        if any(key in item for key in PARAMS if key != MODE) or MODE in item and type(item[MODE]) is not bool:
            raise ValueError("请先开启相邻周期对齐")
        return
    from ..result_contract import composition_fields, describe

    plan = Plan.parse(item)
    inputs = item.get("inputs")
    labels = {"facts":"月度事实","reporting":"独立回执"}
    if (not isinstance(inputs,dict) or set(inputs)!=set(labels)
            or any(not isinstance(x,str) or x==item.get("id") or x not in definitions for x in inputs.values())
            or inputs["facts"]==inputs["reporting"]):
        raise ValueError("请分别绑定已保存的月度事实及独立报送回执，不能绑定自身或同一指标")
    grains={}
    common={*plan.reporting_keys,plan.period}
    for role,label in labels.items():
        src=definitions[inputs[role]]
        if src.get("module")!="aggregate":
            raise ValueError(f"{label}需要已声明的完整通用聚合行")
        fields=composition_fields(describe("aggregate",src),"items")
        keys=plan.keys if role=="facts" else plan.reporting_keys
        if {k for k,s in fields.items() if s.get("group")}!=set((*keys,plan.period)):
            raise ValueError(f"{label}「{inputs[role]}」需要完整粒度：{'、'.join((*keys,plan.period))}")
        grains[role]={d["key"]:(d.get("field"),d.get("grain")) for d in src.get("dimensions",()) if d["key"] in common}
        measures={m["key"]:m for m in src.get("measures",())}
        if role=="facts":
            m=measures.get(plan.value,{})
            if m.get("op") not in ("count","sum") or m.get("unit")!=plan.unit:
                raise ValueError("月度事实需已发布的可加数量、相同单位，不比较均值或比例")
        else:
            receipts, reported = measures.get(plan.receipts,{}), measures.get(plan.reported,{})
            if (receipts.get("op")!="count" or receipts.get("field") or receipts.get("where")
                    or reported.get("op")!="sum" or reported.get("where")):
                raise ValueError("独立回执需要不附加条件的回执行数与明确 0/1 状态列的合计")
    if grains["facts"]!=grains["reporting"]:
        raise ValueError("两份上游的共同分组字段或账期源口径不同，不能靠同名别名对齐")


def _month(raw):
    if not isinstance(raw,str) or not (m:=_MONTH.fullmatch(raw)):
        raise ValueError("上游账期必须为确定的 YYYY-MM 自然月")
    return (int(m[1])-1)*12+int(m[2])-1


def _month_label(month):
    y,m=divmod(month,12)
    return f"{y+1:04}-{m+1:02}"


def _key(row, columns, label):
    key=[]
    for col in columns:
        v=row.get(col)
        if isinstance(v,str) and v.strip() and v.isprintable() and len(v)<=255:
            key.append((1,v))
        elif type(v) is int and abs(v)<=MAX_NUMBER:
            key.append((0,v))
        else:
            raise ValueError(f"{label}含空或非稳定的联合键「{col}」，未生成完整对齐结果")
    return tuple(key)


def _items(result,label):
    from ..result_contract import composition_coverage

    if (not isinstance(result,dict) or composition_coverage(result,"items")!="complete"
            or result.get("complete") is not True or result.get("approximate") is not False):
        raise ValueError(f"{label}结果已裁剪、近似或没有授权完整证据")
    rows=result.get("items")
    if (not isinstance(rows,list) or type(result.get("groups")) is not int or result["groups"]!=len(rows)
            or len(rows)>MAX_ROWS or any(not isinstance(r,dict) for r in rows)):
        raise ValueError(f"{label}实际分组行数与完整证据不一致或超过安全范围")
    return rows


def _scalar(v):
    return None if v is None else int(v) if v.denominator==1 else float(v)


def alignment(plan,inputs):
    if set(inputs)!={"facts","reporting"}:
        raise ValueError("缺少已保存的月度事实或独立报送回执")
    fact_rows=_items(inputs["facts"],"月度事实")
    receipt_rows=_items(inputs["reporting"],"独立回执")
    fact_result, report_result = inputs["facts"], inputs["reporting"]
    if (fact_result.get("units") or {}).get(plan.value)!=plan.unit:
        raise ValueError("本次月度事实的计量单位缺失或与已保存单位冲突")
    if any(fact_result.get(field)!=report_result.get(field) for field in ("version","timezone")):
        raise ValueError("两份上游不是同一份运行快照或方案时区")
    facts=defaultdict(dict)
    receipts={}
    months=set()
    for r in fact_rows:
        p,k=_month(r.get(plan.period)),_key(r,plan.keys,"月度事实")
        if k in facts[p]:
            raise ValueError("月度事实月×联合键重复，未合并")
        facts[p][k]=_quantity(r.get(plan.value),"事实数量")
        months.add(p)
    for r in receipt_rows:
        p,k=_month(r.get(plan.period)),_key(r,plan.reporting_keys,"独立回执")
        if ((p,k) in receipts or _quantity(r.get(plan.receipts),"回执行数")!=1):
            raise ValueError("独立回执月×联合键必须唯一，未合并")
        value=_quantity(r.get(plan.reported),"已报数量")
        if value not in (0,1):
            raise ValueError("唯一回执的已报数量只能为 0 或 1")
        receipts[p,k]=value==1
        months.add(p)
    if months and max(months)-min(months)+1>MAX_MONTHS:
        raise ValueError("最多按连续 120 个自然月对齐；请缩小已授权范围")

    def point(month,key):
        state=receipts.get((month,key[:len(plan.reporting_keys)]))
        fact=facts.get(month,{}).get(key,Fraction(0))
        if state is True:
            return fact,"reported"
        if fact:
            return None,"conflict" if state is False else "no_receipt"
        return None,"missing_report" if state is False else "no_receipt"

    rows,summaries=[],[]
    for current in range(min(months)+1,max(months)+1) if months else ():
        previous=current-1
        all_keys=facts.get(previous,{}).keys()|facts.get(current,{}).keys()
        if len(rows)+len(all_keys)>MAX_ROWS:
            raise ValueError("完整对齐超过 100000 行，请缩小来源；未裁剪为部分结果")
        scope={"previous_month":_month_label(previous),"current_month":_month_label(current)}
        counts=dict.fromkeys(COUNTS,0)
        for key in sorted(all_keys):
            before,b_state=point(previous,key)
            after,a_state=point(current,key)
            delta=pct=None
            flag=None
            counts["group_count"]+=1
            if before is None or after is None:
                state="unconfirmed"
                counts["incomparable_count"]+=1
                reason="；".join(f"{prefix}{STATES[status]}" for prefix,status in (("上期",b_state),("本期",a_state)) if status!="reported")
            else:
                counts["comparable_count"]+=1
                delta=after-before
                pct=100*delta/before if before else None
                state="cleared" if before and not after else "first_seen" if not before and after else (
                    "unchanged_zero" if not before else "comparable")
                flag=bool((pct is not None and abs(pct)>plan.threshold) or (state=="first_seen" and plan.first))
                counts["flagged_count"]+=flag
                reason="上期为零，百分比留空" if pct is None else ""
            rows.append({**dict(zip(plan.keys,(v for _,v in key),strict=True)),**scope,
                         "before":_scalar(before),"after":_scalar(after),"delta":_scalar(delta),"delta_pct":_scalar(pct),
                         "state":state,"state_label":STATES[state],"flagged":flag,
                         "before_reporting":b_state,"after_reporting":a_state,"reason":reason})
        summaries.append({**scope,**counts})
    return {ROWS:rows,SUMMARY:summaries,"status":"ok" if rows else "empty","complete":True,
            "rowset_coverage":{ROWS:"complete",SUMMARY:"complete"},
            "_join_units":{ROWS:{**dict.fromkeys(MEASURES,plan.unit),"delta_pct":"%"}},
            "note":"仅比较相邻自然月；只有独立回执确认为已报的组才能补零。完整覆盖不代表每行都可比。"}


def declared(params):
    from ..result_contract import column

    p=Plan.parse(params)
    month=column("string",group=True)
    dims={**dict.fromkeys(p.keys,column("scalar",group=True)),"current_month":month}
    values={**dict.fromkeys(MEASURES,column("number",p.unit,nullable=True)),
            "delta_pct":column("number","%",nullable=True)}
    texts=dict.fromkeys(("previous_month","state","state_label","before_reporting","after_reporting","reason"),column("string"))
    rows={**dims,**values,**texts,"flagged":column("boolean",nullable=True)}
    counts={k:column("integer") for k in COUNTS}
    return rows,{"current_month":month,"previous_month":column("string"),**counts},[*dims,*values]
