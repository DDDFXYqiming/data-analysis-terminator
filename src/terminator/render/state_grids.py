"""Calendar and cohort grids preserve the distinction between zero and absent data."""
from __future__ import annotations

import re
from datetime import date, datetime, timedelta, timezone

from terminator.render.kpi_card import _name as name, _number as number, format_value as fmt
from terminator.render.share_charts import chart_data, label_text, partial_rows
from terminator.render.table_rows import table_cell as cell

WEEK = ("周一","周二","周三","周四","周五","周六","周日")


def as_date(x):
    if not isinstance(x,str) or re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}",x) is None:
        return None
    try:
        return date.fromisoformat(x)
    except ValueError:
        return None


def count(x):
    n=number(x)
    return int(n) if n is not None and 0<=n<=9007199254740991 and n.is_integer() else None


def blank():
    return dict(headers=[],body=[],low=0,high=0,problem="",note="",col="")


def calendar(data,cfg):
    rows,_,_=chart_data(data,cfg)
    key,value=name(cfg.get("cal_date")) or "date",name(cfg.get("cal_value")) or "value"
    found=[(as_date(cell(r,key)),number(cell(r,value))) for r in rows]
    valid=sorted(t for t,_ in found if t is not None)
    start=as_date(cfg["cal_from"]) if cfg.get("cal_from") else valid[0] if valid else None
    end=as_date(cfg["cal_to"]) if cfg.get("cal_to") else valid[-1] if valid else None
    cutoff=as_date(cfg["cal_cutoff"]) if cfg.get("cal_cutoff") else as_date(data.get("observation_end")) or datetime.now(timezone.utc).date()
    if not start or not end or not cutoff or end<start or (end-start).days>365 or start.year<2 or end.year>=9999:
        return {**blank(),"problem":"需要有效日期；可选范围最多 366 天，起点不能晚于终点"}
    sums={}
    duplicates=0
    for day,x in found:
        if day is None or not start<=day<=end or day>cutoff or x is None:
            continue
        duplicates+=int(day in sums)
        old=sums.get(day,0)
        sums[day]=number(old+x) if old is not None else None
    values=[v for v in sums.values() if v is not None]
    first_day=6 if cfg.get("cal_week")=="sun" else 0
    t=start-timedelta(days=(start.weekday()-first_day)%7)
    body=[]
    while t<=end:
        cells=[]
        for i in range(7):
            d=t+timedelta(days=i)
            x=sums.get(d)
            status="outside" if not start<=d<=end else "pending" if d>cutoff else "missing" if x is None else "observed"
            lab=fmt(x) if status=="observed" else {"pending":"待观察","missing":"缺记录","outside":""}[status]
            cells.append(dict(state=status,value=x if status=="observed" else None,label=lab,sub=d.isoformat() if status!="outside" else ""))
        body.append(dict(name=t.isoformat(),cells=cells))
        t+=timedelta(days=7)
    note=f"同日有效数值求和 · 观察截止 {cutoff} · 0、缺记录、待观察分开"
    if duplicates:
        note+=f" · 合并同日 {duplicates} 行"
    if len(found)>len(valid):
        note+=f" · 排除无效日期 {len(found)-len(valid)} 行"
    if partial_rows(data,len(rows)) or (number(data.get("rows_omitted")) or 0)>0:
        note+=" · 来源截断，仅按已返回记录"
    return dict(blank(),headers=WEEK[first_day:]+WEEK[:first_day],body=body,col="周起始",note=note,
                low=min(values,default=0),high=max(values,default=0))


def cohort(data,cfg):
    rows,_,_=chart_data(data,cfg)
    c,a,d,r,s=(name(cfg.get("cohort_"+k)) or default for k,default in
                (("group","cohort"),("age","age"),("size","cohort_size"),("count","retained"),("status","observation_status")))
    groups={}
    ages=set()
    invalid=0
    counts=cfg.get("cohort_display")=="count"
    for row in rows:
        g=name(cell(row,c))
        age=count(cell(row,a))
        if not re.fullmatch(r"[0-9]{4}-(0[1-9]|1[0-2])",g) or g.startswith("0000") or age is None:
            invalid+=1
            continue
        ages.add(age)
        groups.setdefault(g,{}).setdefault(age,[]).append((count(cell(row,d)),count(cell(row,r)),cell(row,s)))
    if not groups or not ages:
        return {**blank(),"problem":"需要入组月份与相对月龄、原组人数、回访人数和观察状态"}
    cols=sorted(ages)[:24]
    conflict=unknown=0
    high=0
    body=[]
    for month,group in sorted(groups.items())[:60]:
        ns={n for x in group.values() for n,_,_ in x if n is not None}
        n=next(iter(ns)) if len(ns)==1 else None
        conflict+=int(len(ns)>1)
        cells=[]
        for age in cols:
            source=group.get(age,[])
            size,revisit,status=source[0] if len(source)==1 else (None,None,None)
            if status=="pending":
                cells.append(dict(state="pending",label="待观察",value=None))
            elif status=="complete" and n is not None and n>0 and n==size and revisit is not None and revisit<=n:
                v=revisit if counts else revisit/n*100
                high=max(high,v)
                cells.append(dict(state="observed",label=fmt(v)+("" if counts else "%"),value=v,sub=f"{revisit}/{n}"))
            else:
                unknown+=int(bool(source))
                cells.append(dict(state="missing",label="缺记录",value=None))
        body.append(dict(name=f"{month}（人数未核实）" if n is None else f"{month}（{n} 人）",cells=cells))
    note=("回访人数" if counts else "留存率")+" · 每格保留“回访人数/入组人数” · 待观察不进入色阶"
    if invalid:
        note+=f" · 无效入组/月龄 {invalid} 行"
    if conflict:
        note+=f" · {conflict} 组原人数冲突"
    if unknown:
        note+=f" · {unknown} 格来源重复、无效或状态不明"
    if len(ages)>24 or len(groups)>60:
        note+=" · 最多展示 60 组 × 24 月龄"
    if partial_rows(data,len(rows)) or (number(data.get("rows_omitted")) or 0)>0:
        note+=" · 仅展示已返回结果"
    return dict(blank(),headers=[f"第 {a} 月" for a in cols],body=body,col="入组期",note=note,high=high if counts else 100)


def cell_text(c,is_cal):
    sub=c.get("sub")
    if sub and is_cal:
        return f"{sub}：{c['label']}"
    return c["label"]+(f"（{sub}）" if sub else "")


def describe(data,cfg):
    is_cal=cfg["chart_type"]=="calendar"
    grid=calendar(data,cfg) if is_cal else cohort(data,cfg)
    lines=[f"**{label_text(cfg.get('title') or ('日历热力图' if is_cal else '留存矩阵'))}**",""]
    if grid["problem"]:
        return lines+[grid["problem"],""],False
    lines += [label_text(grid["note"]),""]
    header=[grid["col"],*grid["headers"]]
    lines += ["| "+" | ".join(header)+" |","| "+" | ".join(["---"]*len(header))+" |"]
    for row in grid["body"]:
        lines.append("| "+" | ".join([label_text(row["name"]),*[cell_text(c,is_cal) for c in row["cells"]]])+" |")
    if len(grid["body"])>16 or len(grid["headers"])>12:
        lines.extend(["网格较大，完整数据见表。",""])
        return lines,False
    return lines+[""],bool(grid["body"])
