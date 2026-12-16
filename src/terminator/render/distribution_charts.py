"""Opt-in statistical displays; never reconstruct missing source statistics."""
from __future__ import annotations

import json
from math import isfinite
from sys import float_info

from terminator.render.kpi_card import _name as name, _number as number, format_value as fmt
from terminator.render.share_charts import chart_data, label_text, partial_rows
from terminator.render.table_rows import table_cell as cell


def count(value):
    x = number(value)
    return int(x) if x is not None and 0 <= x <= 9007199254740991 and x.is_integer() else None


def clean(value):
    return float(format(value, ".15g"))


def same(a, b):
    return abs(a-b) <= 8*float_info.epsilon * max(abs(a), abs(b), float.fromhex('0x0.0000000000001p-1022'))


def histogram(data, cfg):
    rows, _, _ = chart_data(data, cfg)
    unit = name(cfg.get("dist_unit"))
    empty = dict(bins=[], note="", problem="", unit=unit)
    partial = partial_rows(data, len(rows)) or (number(data.get("rows_omitted")) or 0)>0
    def bad(msg):
        return {**empty, "problem":msg}
    def make(a,b,n):
        return dict(a=a,b=b,n=n,label=f"[{a:.15g}, {b:.15g})")
    if cfg.get("hist_source") == "buckets":
        source = [name(cfg.get(k)) or default for k,default in
                  (("hist_from","from"),("hist_to","to"),("hist_count","doc_count"))]
        values = [(number(cell(r,source[0])),number(cell(r,source[1])),count(cell(r,source[2]))) for r in rows]
        if not values or any(a is None or b is None or n is None or a>=b for a,b,n in values):
            return bad("需要有限、等宽的 [下界, 上界) 区间和非负整数频数，开口桶不绘制")
        values.sort()
        start = values[0][0]
        w = clean(values[0][1]-start)
        msg = "连续等宽箱最多 80 个，请缩小范围或调整分箱宽度"
        if not isfinite(w) or w<=0:
            return bad(msg)
        span = (values[-1][1]-start)/w
        if not isfinite(span) or not 0.5<=span<80.5:
            return bad(msg)
        steps = round(span)
        positions = {}
        for a,b,n in values:
            x = (a-start)/w
            if not isfinite(x):
                return bad(msg)
            i = round(x)
            if not 0<=i<steps or i in positions or not same(clean(start+i*w),a) or not same(clean(start+(i+1)*w),b):
                return bad("分箱不等宽、不对齐或重复；不会把桶的频数重新分箱")
            positions[i] = n
        filled = len(positions)!=steps
        if filled and (partial or cfg.get("hist_fill_empty") is not True):
            return bad("来源桶有截断，不能将缺桶当作频数 0" if partial else "来源未返回部分区间；仅在确认来源省略空箱时补 0")
        bins = [make(clean(start+i*w),clean(start+(i+1)*w),positions.get(i,0)) for i in range(steps)]
        n=sum(b["n"] for b in bins)
        v,t=(count(cell(data,name(cfg.get(k)))) if cfg.get(k) else None for k in ("hist_valid_total","hist_all_total"))
        out = v-n if v is not None and v>=n and not partial else "未提供"
        missing = t-v if v is not None and t is not None and t>=v else "未提供"
        return {**empty,"bins":bins,"note":f"已聚合桶 · 左闭右开 · 范围外 {out} · 缺失 {missing}"+(" · 来源只返回部分桶" if partial else " · 已按来源口径补空箱" if filled else "")}
    key = name(cfg.get("hist_value"))
    if not key:
        return bad("请选择一列原始数值，或切换到已聚合桶")
    start = number(cfg.get("hist_start")) or 0
    w = number(cfg.get("hist_width"))
    w = 10 if w is None else w
    steps = 3 if cfg.get("hist_bins") is None else count(cfg["hist_bins"])
    if w<=0 or steps is None or not 1<=steps<=80:
        return bad("箱宽要大于 0，箱数须为 1–80 的整数")
    edges = [clean(start+i*w) for i in range(steps+1)]
    if any(not isfinite(e) or (i and e<=edges[i-1]) for i,e in enumerate(edges)):
        return bad("分箱边界越界或无法区分，请缩小起点或增加箱宽")
    from bisect import bisect_right
    bins = [make(a,b,0) for a,b in zip(edges,edges[1:])]
    missing=out=0
    for r in rows:
        x=number(cell(r,key))
        if x is None:
            missing+=1
            continue
        i=bisect_right(edges,x)-1
        if i<0 or i>=steps:
            out+=1
        else:
            bins[i]["n"]+=1
    return {**empty,"bins":bins,"note":f"原始行 · 左闭右开 · 范围外 {out} · 缺失 {missing}"+(" · 仅统计已返回行" if partial else "")}


def outliers(v):
    if v is None or v=="":
        return []
    x=number(v)
    if x is not None:
        return [x]
    if isinstance(v,str):
        v=v.strip()
        if not v:
            return []
        if v.startswith("["):
            try:
                v=json.loads(v)
            except ValueError:
                return None
        else:
            v=v.replace("，",",").split(",")
    if not isinstance(v,list) or len(v)>200:
        return None
    a=[number(x) for x in v]
    return a if None not in a else None


def boxplot(data,cfg):
    rows,_,_=chart_data(data,cfg)
    fields=[name(cfg.get("box_"+k)) for k in ("low","q1","median","q3","high")]
    label=name(cfg.get("box_label")) or "key"
    out_key,n_key=name(cfg.get("box_outliers")),name(cfg.get("box_n"))
    result=dict(groups=[],errors=[],note="",problem="",unit=name(cfg.get("dist_unit")))
    if not all(fields) or not rows:
        return {**result,"problem":"请绑定组名与来源中的五数；不使用四分位猜测须线"}
    names=set()
    for i,r in enumerate(rows):
        group=name(cell(r,label))
        stats=[number(cell(r,v)) for v in fields]
        points=outliers(cell(r,out_key)) if out_key else []
        n=count(cell(r,n_key)) if n_key else None
        if not group or group in names:
            result["errors"].append(f"{group or f'第 {i+1} 行'}："+("组别重复" if group else "缺组名"))
            continue
        names.add(group)
        labels=("下须","Q1","中位数","Q3","上须")
        if None in stats:
            result["errors"].append(f"{group}：{labels[stats.index(None)]}缺失或不是数值")
            continue
        backwards=next((i for i in range(1,len(stats)) if stats[i]<stats[i-1]),None)
        if backwards is not None:
            result["errors"].append(f"{group}：{labels[backwards]}小于{labels[backwards-1]}，五数顺序不合法")
            continue
        if points is None or any(stats[0]<=x<=stats[4] for x in points):
            result["errors"].append(group+"：异常点字段不是有效区间外数值")
            continue
        result["groups"].append(dict(name=group,stats=stats,out=points,n=n))
    partial=partial_rows(data,len(rows)) or (number(data.get("rows_omitted")) or 0)>0
    result["note"]="须线："+(name(cfg.get("box_rule")) or "来源给定")+"；"+("仅显示来源异常点" if out_key else "未绑定异常点，不推算")
    if len(result["groups"])>80:
        result["note"]+="；仅展示前 80 组"
    if partial:
        result["note"]+="；仅展示已返回的组"
    result["groups"]=result["groups"][:80]
    return result


def describe(data,cfg):
    is_hist=cfg.get("chart_type")=="histogram"
    m=histogram(data,cfg) if is_hist else boxplot(data,cfg)
    lines=[f"**{label_text(cfg.get('title') or ('直方图' if is_hist else '箱线图'))}**",""]
    if m["problem"]:
        return lines+[m["problem"],""], False
    lines += [label_text(m["note"]),""]
    if m["unit"]:
        lines += [f"数值单位：{label_text(m['unit'])}",""]
    if is_hist:
        lines += ["| 区间 | 频数 |","| --- | ---: |"]
        lines += [f"| {b['label']} | {b['n']} |" for b in m["bins"]]
        drawable=bool(m["bins"])
    else:
        lines += [label_text(e) for e in m["errors"]]+[""] if m["errors"] else []
        lines += ["| 组别 | 下须 | Q1 | 中位数 | Q3 | 上须 | 异常点 | 样本量 |","| --- | ---: | ---: | ---: | ---: | ---: | --- | ---: |"]
        lines += ["| "+" | ".join([label_text(g["name"]),*[fmt(x) for x in g["stats"]],
                "、".join(fmt(x) for x in g["out"]) or "—",str(g["n"]) if g["n"] is not None else "—"])+" |" for g in m["groups"]]
        drawable=bool(m["groups"])
    return lines+[""],drawable
