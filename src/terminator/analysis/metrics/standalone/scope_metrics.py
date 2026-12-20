"""Explicit denominators and exact object-set conversion on portable data."""
from __future__ import annotations

import json
from collections import defaultdict
from decimal import Decimal, localcontext

from terminator.analysis.metrics.standalone.contributions import decimal, docs, numeric, ratio
from terminator.analysis.portable import AnalysisSpec, Condition, Dimension, Measure

SHARE_LABELS = dict(parent="父组", key="对象", numerator="分子", denominator="分母", pct="占比（%）",
                    basis="分母范围", state="状态")
CONVERSION_LABELS = dict(group="分组", scopeType="口径", base="基数对象数", converted="交集对象数",
                         pct="对象转化率（%）", only_conversion="仅命中转化对象", excluded="排除空键记录", state="状态")


def exact_key(x):
    return (type(x).__name__,json.dumps(x,ensure_ascii=False,default=str,separators=(",",":")))


def opt(desc, default, *choices):
    return docs("enum",desc,default=default,options=list(choices))


def complete(data):
    return data.get("complete") is True and data.get("approximate") is False


def total(xs):
    values=[x for x in xs if x is not None]
    return sum(values,Decimal(0)) if values else None


def term(p,k):
    return p.get(k) or None


def top_n(p):
    n=p.get("share_top_n")
    if n is not None and (type(n) is not int or not 1<=n<=10_000):
        raise ValueError("仅展示前 N 必须是 1–10000 的整数")
    return n


def group_top_n(p):
    n = p.get("share_group_top_n")
    if n is not None and (type(n) is not int or not 1 <= n <= 10_000 or not p.get("share_parent_field")):
        raise ValueError("每父组头部须指定父组字段，且前 N 为 1–10000 的整数")
    return n


def share_scope(p):
    basis=p.get("share_basis","share_all")
    if basis not in {"share_all","share_parent","share_selected"}:
        raise ValueError("占比分母只能选方案全体、对象父组或业务筛选范围")
    if basis=="share_parent" and not p.get("share_parent_field"):
        raise ValueError("选择父组分母必须指定父组字段")
    top_n(p)
    group_top_n(p)
    return basis


def filter_plan(p):
    field=term(p,"share_filter_field")
    raw=term(p,"share_filter_values")
    if bool(field)!=bool(raw):
        raise ValueError("业务筛选须同时填写字段和精确值")
    if not field:
        return None,set()
    if not isinstance(raw,str):
        raise ValueError("业务筛选值得用文本填写")
    values={x.strip() for x in raw.replace("，",",").split(",") if x.strip()}
    if not values or len(values)>100:
        raise ValueError("业务筛选须填写 1–100 个精确值，多个值以逗号分开")
    return field,values


class ScopeShare:
    module="scope_share"
    EXACT_RESULT_VALUES=True
    PARAM_SCHEMA={
        "share_key_field":docs("string","被比较的对象或明细分组",True,fieldType="not_datetime"),
        "share_parent_field":docs("string","可选父组（同名对象按实际父组路径分开）",fieldType="not_datetime"),
        "share_amount_field":docs("string","可加数值字段；留空使用记录数",fieldType="numeric"),
        "share_basis":opt("分母基数","share_all","share_all","share_parent","share_selected"),
        "share_filter_field":docs("string","业务筛选字段，不同于仅隐藏展示行",fieldType="not_datetime"),
        "share_filter_values":docs("string","筛选字段精确值，多值用逗号分开"),
        "share_top_n":docs("integer","按分子仅展示前 N，不改变分母"),
        "share_group_top_n":docs("integer","每个父组独立取命中量前 N 个正值且有键的对象，同时列出占父组全量和筛选命中量的份额；不改变原表"),
    }
    PARAM_KEYS=tuple(PARAM_SCHEMA)

    def build_analysis(self,definition):
        if definition.inputs:
            raise ValueError("范围占比必须用完整原数据计算分母，不能绑定显示截断的结果")
        p=definition.params
        child,parent=term(p,"share_key_field"),term(p,"share_parent_field")
        if not child or child==parent:
            raise ValueError("对象和父组必须是不同字段")
        share_scope(p)
        f,_=filter_plan(p)
        dims=[Dimension(key="item",field=child)]
        if parent:
            dims.append(Dimension(key="parent",field=parent))
        if f and f not in {child,parent}:
            dims.append(Dimension(key="filter_value",field=f))
        field=term(p,"share_amount_field")
        return AnalysisSpec(dimensions=dims,measures=[Measure(key="value",op="sum" if field else "count",field=field)])

    def build_query(self,definition,context):
        return None

    def normalize(self,definition,response,context):
        with localcontext() as ctx:
            ctx.prec=52
            return scope_share(definition.params,response)


def token(x):
    return ("true" if x else "false") if type(x) is bool else str(x) if x is not None else None


def scope_share(p,data):
    scope=share_scope(p)
    f,allowed=filter_plan(p)
    parent=term(p,"share_parent_field")
    filter_key="item" if f==p.get("share_key_field") else "parent" if f==parent else "filter_value"
    note={"share_all":"方案全体（仍受方案固定边界限制）",
          "share_parent":"相同父组的全量数据（业务筛选前）",
          "share_selected":"通过本指标业务筛选的所有对象"}[scope]
    base=dict(scopeSeries=True,labels=SHARE_LABELS,scope=f"{note}；前 N 只限制展示，不影响分母。")
    group_limit = group_top_n(p)
    if not complete(data):
        if group_limit is not None:
            base.update(headRows=[], headItems=[])
        return dict(base,rows=[],status="incomplete",reason="来源不完整，不计算占比")
    all_v=[]
    parent_values=defaultdict(list)
    parents = {}
    selection={}
    for fact in data.get("items",()):
        child,group=fact.get("item"),fact.get("parent") if parent else "全部"
        root_id,child_id=exact_key(group),exact_key(child)
        value=decimal(fact.get("value"))
        if group_limit is not None:
            if value is not None and value < 0:
                raise ValueError("每父组头部份额需要非负的可加统计量，不能用正负抵消后的数作为分母")
            parents[root_id] = group
        all_v.append(value)
        parent_values[root_id].append(value)
        if f and token(fact.get(filter_key)) not in allowed:
            continue
        entry=selection.setdefault((root_id,child_id),(group,child,[]))
        entry[2].append(value)
    all_value=total(all_v)
    selected_value=total(v for _,_,values in selection.values() for v in values)
    parent_totals={k:total(v) for k,v in parent_values.items()}
    rows=[]
    for (root_id,child_id),(group,child,values) in selection.items():
        x=total(values)
        d=all_value if scope=="share_all" else selected_value if scope=="share_selected" else parent_totals.get(root_id)
        row=dict(parent=group,key=child,numerator=numeric(x),denominator=numeric(d),
                 pct=ratio(x,d) if x is not None and d else None,basis=note,
                 state="分子无有效值" if x is None else "分母无有效值" if d is None else "分母为零" if d==0 else "可算")
        rows.append((x,root_id,child_id,row))
    rows.sort(key=lambda x:(x[0] is None,x[0].copy_negate() if x[0] is not None else Decimal(0),x[1],x[2]))
    if group_limit is not None:
        base.update(group_heads(rows, parents, parent_totals, group_limit))
    limited=[x[3] for x in rows[:top_n(p)]]
    return dict(base,rows=limited,status="ok" if limited else "empty",allTotal=numeric(all_value),
                selectedTotal=numeric(selected_value),groups=len(rows),listed=len(limited))


def group_heads(ordered_rows, parents, parent_totals, limit):
    # The complete result is already sorted by selection amount and a stable typed key.
    # Partition before clipping so busy parents do not consume another parent's head.
    by_parent = defaultdict(list)
    for amount, group_id, _, row in ordered_rows:
        by_parent[group_id].append((row["key"], amount))

    def shares(amount, all_amount, hit_amount):
        return dict(head_amount=numeric(amount), all_amount=numeric(all_amount), hit_amount=numeric(hit_amount),
                    all_pct=ratio(amount, all_amount) if amount is not None else None,
                    hit_pct=ratio(amount, hit_amount) if amount is not None else None)

    summary, items = [], []
    for group_id, parent in sorted(parents.items()):
        eligible = by_parent[group_id]
        all_amount = parent_totals[group_id]
        hit_amount = total(amount for _, amount in eligible) if eligible else (
            Decimal(0) if all_amount is not None else None)
        selected = [(key, amount) for key, amount in eligible
                    if key not in (None, "") and amount is not None and amount > 0][:limit]
        amount = sum((amount for _, amount in selected), Decimal(0)) if hit_amount is not None else None
        summary.append(dict(parent=parent, top_n=limit, head_items=len(selected),
                            **shares(amount, all_amount, hit_amount)))
        items.extend(dict(parent=parent, key=key, rank=rank, **shares(amount, all_amount, hit_amount))
                     for rank, (key, amount) in enumerate(selected, 1))
    return dict(headRows=summary, headItems=items)


def condition_schema(prefix, label):
    return {
        f"{prefix}_field":docs("string",f"{label}条件字段",True),
        f"{prefix}_op":opt(f"{label}条件的比较方式","eq","eq","ne","gt","gte","lt","lte","is_null","not_null"),
        f"{prefix}_value":docs("string",f"{label}比较值；为空/非空不填"),
    }


def criterion(p,prefix,types):
    field=term(p,f"{prefix}_field")
    op=p.get(f"{prefix}_op","eq")
    value=p.get(f"{prefix}_value")
    if not field:
        raise ValueError(f"请选择{'基数' if prefix=='base' else '转化'}条件字段")
    if op in {"is_null","not_null"}:
        return Condition(field=field,op=op)
    if value is None or value=="":
        raise ValueError(f"请填写{'基数' if prefix=='base' else '转化'}条件的比较值")
    kind=types.get(field)
    if kind=="boolean":
        if isinstance(value,str) and value.lower() in {"true","false","是","否"}:
            value=value.lower() in {"true","是"}
        if type(value) is not bool:
            raise ValueError("布尔比较值请用 true/false 或 是/否")
    elif kind=="integer":
        value=int(value)
    elif kind in {"float","number"}:
        value=float(value)
    return Condition(field=field,op=op,value=value)


class ObjectConversion:
    module="object_conversion"
    ANALYSIS_NEEDS_CONTEXT=True
    PARAM_SCHEMA={
        "conversion_object_field":docs("string","用来找同一对象的稳定键",True,fieldType="not_datetime"),
        "conversion_group_field":docs("string","可选分组，各组分别求交，再按对象重算全体",fieldType="not_datetime"),
        "conversion_month_field":docs("string","可选业务日期，按月分别重算；不能与普通分组同时选择",fieldType="datetime"),
        **condition_schema("base","基数"),
        **condition_schema("conversion","转化"),
    }
    PARAM_KEYS=tuple(PARAM_SCHEMA)

    def build_analysis(self,definition,context=None):
        if definition.inputs:
            raise ValueError("对象转化需要原始记录，不能使用已聚合的人数交集")
        p=definition.params
        key,group=term(p,"conversion_object_field"),term(p,"conversion_group_field")
        month=term(p,"conversion_month_field")
        if group and month:
            raise ValueError("普通分组与月份分组只能选择一个")
        if not key or key in (group,month):
            raise ValueError("对象键必须非空、与分组字段不同")
        types=(context or {}).get("data_profile",{}).get("field_types",{})
        d=[Dimension(key="object_key",field=key)]
        if group or month:
            d.append(Dimension(key="group",field=group or month,grain="month" if month else None))
        return AnalysisSpec(dimensions=d,measures=[
            Measure(key="records",op="count"),
            Measure(key="base_hits",op="count",where=[criterion(p,"base",types)]),
            Measure(key="conversion_hits",op="count",where=[criterion(p,"conversion",types)]),
        ])

    def build_query(self,definition,context):
        return None

    def normalize(self,definition,response,context):
        params=definition.params
        monthly=bool(params.get("conversion_month_field"))
        return object_conversion(response,bool(params.get("conversion_group_field")) or monthly,monthly=monthly)


def actual_month_labels(months, complete_period):
    """Render a label from observed facts, never from today's date or a draft filename."""
    formats = ("monthLabel", "monthLabelShort", "monthLabelSpaced", "monthLabelIso", "monthLabelSlash", "monthLabelDot")
    if not months or not complete_period:
        return dict.fromkeys(formats, "期间待核对")
    low,high=min(months),max(months)
    if low!=high:
        display=f"{low.year}年{low.month}月至{high.year}年{high.month}月"
        return dict.fromkeys(formats,display)
    return dict(zip(formats, (f"{low.year}年{low.month}月", f"{low.month}月", f"{low.month} 月",
                             low.strftime("%Y-%m"), low.strftime("%Y/%m"), low.strftime("%Y.%m")),strict=True))


def object_conversion(data,grouped,*,monthly=False):
    base=dict(scopeSeries=True,labels=CONVERSION_LABELS,
              scope="同一个对象可在不同记录命中两条件，不要求先后。分组内分别求交，全体跨组重新去重求交。")
    if not complete(data):
        return dict(base,rows=[],groupRows=[],status="incomplete",reason="来源不完整，不计算对象交集")
    global_set=(set(),set())
    groups={}
    missing=defaultdict(int)
    for item in data.get("items",()):
        group=item.get("group") if grouped else "全部"
        group_id=exact_key(group)
        pair=groups.setdefault(group_id,(group,set(),set()))
        key=item.get("object_key")
        if key is None or key=="":
            missing[group_id]+=item["records"]
            continue
        identity=exact_key(key)
        for i, name in enumerate(("base_hits","conversion_hits")):
            if item[name]>0:
                pair[1+i].add(identity)
                global_set[i].add(identity)

    def row(name, kind, left,right,excluded):
        intersection=len(left & right)
        return dict(group=name,scopeType=kind,base=len(left),converted=intersection,
                    pct=ratio(Decimal(intersection),Decimal(len(left))),only_conversion=len(right-left),
                    excluded=excluded,state="可算" if left else "基数为零")

    whole=row("全部","全体",*global_set,sum(missing.values()))
    rows=[whole] + [row(name,"组内",left,right,missing[key]) for key,(name,left,right) in sorted(groups.items())] if grouped else [whole]
    groups_rows=rows[1:]
    period_labels={}
    if monthly:
        from datetime import date
        by_month={date.fromisoformat(str(r["group"])[:7]+"-01"):r for r in groups_rows if r["group"]}
        period_labels = actual_month_labels(by_month, not any(not r["group"] for r in groups_rows))
        if by_month:
            low,high=min(by_month),max(by_month)
            start,end=low.year*12+low.month-1,high.year*12+high.month-1
            if end-start>=120:
                return dict(base,rows=rows,groupRows=[],status="incomplete",reason="跨度超过 120 个月，请缩小区间",
                            baseObjects=whole["base"],convertedObjects=whole["converted"],rate=whole["pct"],
                            onlyConversion=whole["only_conversion"],excluded=whole["excluded"],**period_labels)
            groups_rows=[]
            for idx in range(start,end+1):
                month=date(idx//12,idx%12+1,1)
                hit=by_month.get(month)
                label=month.isoformat()[:7]
                groups_rows.append({**hit,"group":label} if hit else dict(group=label,scopeType="组内",base=None,
                                    converted=None,pct=None,only_conversion=None,excluded=None,state="缺少当月记录"))
        else:
            groups_rows=[]
    return dict(base,rows=rows,groupRows=groups_rows,status="ok",baseObjects=whole["base"],convertedObjects=whole["converted"],
                rate=whole["pct"],onlyConversion=whole["only_conversion"],excluded=whole["excluded"], **period_labels)
