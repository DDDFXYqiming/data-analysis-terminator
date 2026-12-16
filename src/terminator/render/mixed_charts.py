"""Explicit axis configuration and truthful visible Pareto ranges."""
from __future__ import annotations

from math import isfinite

from terminator.render.kpi_card import _name as name, _number as number, format_value
from terminator.render.share_charts import chart_data, label_text, partial_rows
from terminator.render.table_rows import table_cell as cell


def mixed(data,cfg):
    rows,_,_=chart_data(data,cfg)
    key,limit=name(cfg.get("mixed_label")) or "key",max(1,min(120,int(number(cfg.get("limit")) or 120)))
    blank=dict(problem="",note="",labels=[],series=[],threshold=None,cross=-1)
    if cfg["chart_type"]=="pareto":
        field,provided=name(cfg.get("mixed_a")) or "count",name(cfg.get("pareto_rate"))
        by=[(name(cell(r,key)),number(cell(r,field)),number(cell(r,provided)) if provided else None) for r in rows]
        if not by or any(not k or v is None or v<0 for k,v,_ in by) or len({k for k,_,_ in by})!=len(by):
            return {**blank,"problem":"需要不同类别和可加的非负原值；请先核对分类或汇总"}
        by.sort(key=lambda p:-p[1])
        total_field=name(cfg.get("pareto_total"))
        partial=partial_rows(data,len(rows)) or (number(data.get("rows_omitted")) or 0)>0
        total_sum=sum(v for _,v,_ in by)
        total=number(cell(data,total_field)) if total_field else total_sum if cfg.get("pareto_complete") is True and not partial else None
        note=""
        if provided:
            scale=100 if cfg.get("pareto_rate_scale")=="ratio" else 1
            vals=[r*scale if r is not None else None for _,_,r in by]
            bad=any(x is None or x<0 or x>100 or (i>0 and (vals[i-1] is None or x<vals[i-1])) for i,x in enumerate(vals))
            vals=[None]*len(by) if bad else vals
            if bad:
                note="累计列缺失、越界或不单调，未绘制累计线"
        elif total is None or not isfinite(total_sum) or total_sum>total+1e-8 or total<=0:
            vals=[None]*len(by)
            note="总量为零，累计比例不可算" if total==0 else "类别合计超过指定总量，未绘累计线" if total is not None and total_sum>total+1e-8 else "全量未核实，未按榜单归一到 100%"
        else:
            running=0
            vals=[]
            for _,v,_ in by:
                running+=v
                vals.append(running/total*100)
            note="以显式全量为分母；只画已返回类别" if partial else "按全量计算，展示上限不改变分母"
        target=number(cfg.get("pareto_threshold"))
        target=80 if target is None else target
        threshold=target if 0<target<=100 else None
        cross=next((i for i,n in enumerate(vals) if threshold is not None and n is not None and n+1e-8>=threshold),-1)
        if threshold is not None and any(x is not None for x in vals):
            t=format_value(threshold)+"%"
            note+=("；" if note else "")+(f"{t} 首次达标：{by[cross][0]}（前 {cross+1} 类）" if 0<=cross<limit else f"{t} 未在可见范围内达标")
        return dict(blank,labels=[k for k,_,_ in by[:limit]],threshold=threshold,cross=cross if cross<limit else -1,
                    note=note,series=[dict(field=field,kind="bar",axis=0,unit=name(cfg.get("mixed_a_unit")),percent=False,values=[n for _,n,_ in by[:limit]]),
                         dict(field="累计占比",kind="line",axis=1,unit="%",percent=True,values=vals[:limit])])
    entries=[(name(cell(r,key)),r) for r in rows if name(cell(r,key))]
    if not entries or len({k for k,_ in entries})!=len(entries):
        return {**blank,"problem":"标签缺失或同标签有多行，请绑定按标签汇总的数据"}
    shown=entries[:limit]
    series=[]
    for i,k in enumerate(("a","b")):
        field=name(cfg.get("mixed_"+k))
        if not field:
            continue
        get=lambda suffix:cfg.get("mixed_"+k+"_"+suffix)
        scale=get("scale")
        percent=scale in ("ratio","percent")
        vals=[number(cell(r,field)) for _,r in shown]
        if scale=="ratio":
            vals=[number(x*100) if x is not None else None for x in vals]
        series.append(dict(field=field,kind="line" if (get("kind") or ("line" if i else "bar"))=="line" else "bar",
                           axis=1 if (get("axis") or ("right" if i else "left"))=="right" else 0,
                           unit="%" if percent else name(get("unit")),percent=percent,values=vals))
    if len(series)!=2 or series[0]["field"]==series[1]["field"]:
        return {**blank,"problem":"请分别绑定两条不同的数值序列"}
    a,b=series
    if a["axis"]==b["axis"] and (a["unit"],a["percent"])!=(b["unit"],b["percent"]):
        return {**blank,"problem":"同一坐标轴的单位不一致，请将不同单位的序列分到另一侧"}
    note=f"按输入顺序只展示前 {len(shown)} 类" if len(entries)>len(shown) else ""
    if cfg.get("mixed_fixed_percent") is True and any(s["percent"] and any(x is not None and (x<0 or x>100) for x in s["values"]) for s in series):
        note+=("；" if note else "")+"有数值超出 0–100%，请核对比例尺度或关闭固定轴"
    return dict(blank,labels=[k for k,_ in shown],series=series,note=note)


def describe(data,cfg):
    chart=mixed(data,cfg)
    lines=[f"**{label_text(cfg.get('title') or '量率对照')}**",""]
    if chart["problem"]:
        return lines+[chart["problem"],""],False
    if chart["note"]:
        lines += [label_text(chart["note"]),""]
    head=["类别"]+[label_text(s["field"])+(f"（{'右轴' if s['axis'] else '左轴'}{' '+label_text(s['unit']) if s['unit'] else ''}）") for s in chart["series"]]
    lines += ["| "+" | ".join(head)+" |","| "+" | ".join("---" if not i else "---:" for i in range(len(head)))+" |"]
    for i,label in enumerate(chart["labels"]):
        values=[format_value(s["values"][i])+label_text(s["unit"]) if s["values"][i] is not None else "缺失" for s in chart["series"]]
        lines.append("| "+ " | ".join([label_text(label),*values])+" |")
    return lines+[""],any(any(x is not None for x in s["values"]) for s in chart["series"])
