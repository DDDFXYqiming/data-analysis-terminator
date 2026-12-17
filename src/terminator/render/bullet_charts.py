"""Explicit per-row goals and shared axes for a bullet plot."""
from __future__ import annotations

from math import isfinite

from terminator.render.kpi_card import _name as text, _number as number, format_value as fmt
from terminator.render.share_charts import chart_data, label_text, partial_rows
from terminator.render.table_rows import table_cell as cell


def bullet(data,cfg):
    rows,_,_=chart_data(data,cfg)
    low=cfg.get("bullet_direction")=="lower"
    unit=text(cfg.get("bullet_unit"))
    base=dict(lower=low,unit=unit,bars=[],min=0,max=0,note="",problem="")
    actual_key,target_key,k=(text(cfg.get("bullet_"+v)) for v in ("actual","target","label"))
    k=k or "key"
    fixed=number(cfg.get("bullet_fixed_target"))
    if not actual_key or (not target_key and fixed is None):
        return {**base,"problem":"请绑定同单位的实绩与目标，或明确指定固定目标"}
    names=set()
    dropped=invalid=0
    vals=[]
    l,h=(text(cfg.get("bullet_"+k)) for k in ("lo","hi"))
    for r in rows:
        name=text(cell(r,k))
        if not name or name in names:
            dropped+=1
            continue
        names.add(name)
        actual=number(cell(r,actual_key))
        target=number(cell(r,target_key)) if target_key else fixed
        delta=number(actual-target) if actual is not None and target is not None else None
        need=max(0,delta if low else -delta) if delta is not None else None
        status="无实绩" if actual is None else "无目标" if target is None else "不可算" if need is None else "未达" if need>0 else "达标"
        lo=number(cell(r,l)) if l else number(cfg.get("bullet_fixed_lo"))
        hi=number(cell(r,h)) if h else number(cfg.get("bullet_fixed_hi"))
        band=lo is not None and hi is not None and lo<=hi
        invalid+=int(not band and (lo is not None or hi is not None))
        vals.append(dict(name=name,actual=actual,target=target,delta=delta,need=need,lo=lo if band else None,hi=hi if band else None,status=status))
    if cfg.get("bullet_sort")=="gap":
        vals.sort(key=lambda b:(b["need"] is None,-(b["need"] or 0)))
    elif cfg.get("bullet_sort")=="delta":
        vals.sort(key=lambda b:(b["delta"] is None,b["delta"] or 0))
    n=max(1,min(40,int(number(cfg.get("limit")) or 40)))
    bars=vals[:n]
    endpoints=[b[k] for b in bars for k in ("actual","target","lo","hi") if b[k] is not None]
    if not bars or not endpoints:
        return {**base,"problem":"没有可用的实绩、目标或区间"}
    xmin,xmax=min(0,*endpoints),max(0,*endpoints)
    if not isfinite(xmax-xmin):
        return {**base,"problem":"实绩与目标范围过大，无法绘制共同数轴"}
    note=("越低越好" if low else "越高越好")+" · 色条是实绩，短竖线是目标，浅底是已绑定区间"
    if len(vals)>n:
        note+=f" · 仅展示前 {n} 行"
    if dropped:
        note+=f" · 排除 {dropped} 条缺少组名或重复组的行"
    if invalid:
        note+=f" · {invalid} 行区间缺失或颠倒，未绘"
    if partial_rows(data,len(rows)) or (number(data.get("rows_omitted")) or 0)>0:
        note+=" · 仅使用已返回的行"
    return dict(base,bars=bars,min=xmin,max=xmax,note=note)


def describe(data,cfg):
    m=bullet(data,cfg)
    lines=[f"**{label_text(cfg.get('title') or '实绩目标子弹图')}**",""]
    if m["problem"]:
        return lines+[m["problem"],""],False
    lines += [label_text(m["note"]),""]
    if m["unit"]:
        lines += [f"数值单位：{label_text(m['unit'])}",""]
    lines += ["| 对象 | 实绩 | 目标 | 实绩减目标 | 待改善量 | 评价 | 绑定区间 |",
              "| --- | ---: | ---: | ---: | ---: | --- | --- |"]
    for b in m["bars"]:
        delta=b["delta"]
        gap=("+" if delta is not None and delta>0 else "")+fmt(delta) if delta is not None else "—"
        band=f"{fmt(b['lo'])}–{fmt(b['hi'])}" if b["lo"] is not None else "—"
        lines.append("| "+" | ".join([label_text(b["name"]),fmt(b["actual"]) if b["actual"] is not None else "—",
                fmt(b["target"]) if b["target"] is not None else "—",gap,fmt(b["need"]) if b["need"] is not None else "—",b["status"],band])+" |")
    return lines+[""],bool(m["bars"])
