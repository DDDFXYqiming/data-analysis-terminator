"""Display-only funnel and waterfall; no changes to metric execution."""
from __future__ import annotations

from math import isfinite

from terminator.render.kpi_card import _name as name, _number as number, format_value
from terminator.render.share_charts import chart_data, label_text, partial_rows
from terminator.render.table_rows import table_cell as cell


def funnel(data, cfg):
    rows, _, _ = chart_data(data, cfg)
    label, value, rank = (name(cfg.get(k)) or d for k, d in
        (("sequence_label","step"), ("sequence_value","count"), ("sequence_order","step_index")))
    steps = [(name(cell(row,label)), number(cell(row,rank)),number(cell(row,value))) for row in rows]
    values_valid = all(label and n is not None and n >= 0 for label, _, n in steps)
    order_valid = all(i is not None and i >= 1 and i.is_integer() for _, i, _ in steps) and len({i for _, i, _ in steps}) == len(steps)
    if order_valid:
        steps.sort(key=lambda x:x[1])
    increase = any(n is not None and prev is not None and n > prev for (_, _, n), (_, _, prev) in zip(steps[1:],steps))
    confirmed = cfg.get("sequence_confirmed") is True or (number(data.get("step_count")) == len(rows) and "final_rate" in data)
    verified = confirmed and order_valid and values_valid and not increase
    incomplete = cfg.get("sequence_incomplete") is True or partial_rows(data,len(rows)) or (number(data.get("truncated")) or 0) > 0
    first = steps[0][2] if steps else 0
    values = []
    for i, (label, index, n) in enumerate(steps):
        prior = steps[i-1][2] if i else None
        values.append((label,index,n,prior-n if verified and prior is not None and n is not None else None,
                       n/prior*100 if verified and prior and n is not None else None,
                       n/first*100 if verified and first and n is not None else None))
    return verified,incomplete,values


def waterfall(data, cfg):
    rows, _, _ = chart_data(data, cfg)
    key, value, order = (name(cfg.get(k)) or d for k,d in
        (("sequence_label","group"),("sequence_value","delta"),("sequence_order","")))
    def edge(key, fallback):
        n = number(cfg.get(key))
        return n if n is not None else number(cell(data, name(cfg.get(key+"_field")) or fallback))
    start, end = edge("waterfall_start","before_total"), edge("waterfall_end","after_total")
    items = [(name(cell(row,key)),number(cell(row,value)),number(cell(row,order)) if order else None) for row in rows]
    partial = partial_rows(data,len(rows)) or (number(data.get("rows_omitted")) or 0) > 0
    if start is None or end is None or not items or any(not label or n is None for label,n,_ in items):
        return [],"需要期初、期末和全部有效的变化行",partial,None
    if cfg.get("waterfall_sort") is True:
        items.sort(key=lambda x:-abs(x[1]))
    elif order and all(x[2] is not None for x in items):
        items.sort(key=lambda x:x[2])
    limit = max(1,min(30,int(number(cfg.get("limit")) or 30)))
    shown = [(k,n) for k,n,_ in items[:limit]]
    if len(items) > len(shown) and not partial:
        used = {k for k,_,_ in items}
        label,i = "其余",1
        while label in used:
            label = f"其余变化（{i}）"
            i += 1
        shown.append((label,sum(n for _,n,_ in items[limit:])))
    balance = start
    output = [("期初",start,0,start,True)]
    for key,delta in shown:
        output.append((key,delta,balance,balance+delta,False))
        balance += delta
    output.append(("期末",end,0,end,True))
    difference = end - (start + sum(n for _,n,_ in items))
    if not isfinite(difference) or any(not isfinite(x[3]) for x in output):
        return [],"变化数值超出可计算范围",partial,None
    return output,"",partial,difference


def describe(data, cfg):
    lines = [f"**{label_text(cfg.get('title') or '有序过程')}**",""]
    if cfg["chart_type"] == "funnel":
        valid,incomplete,steps = funnel(data,cfg)
        if incomplete:
            lines += ["观察窗口不足或来源截断，不能把未完成直接视为流失。",""]
        if not valid:
            lines += ["请核对来源：步骤顺序无效、包含独立计数或后一步人数大于前一步；不计算转化率。",""]
        lines += ["| 步骤 | 剩余人数 | 本步流失 | 逐步转化 | 累计转化 |",
                  "| --- | ---: | ---: | ---: | ---: |"]
        for label,_,n,lost,rate,total in steps:
            cells = [format_value(n), "—" if lost is None else format_value(lost),
                     "—" if rate is None else format_value(rate)+"%", "—" if total is None else format_value(total)+"%"]
            lines.append(f"| {label_text(label)} | "+" | ".join(cells)+" |")
        return lines+[""],bool(steps and valid)
    steps,problem,partial,difference = waterfall(data,cfg)
    if problem:
        return lines+[problem,""],False
    if partial:
        lines += ["来源不完整，不补造其余；柱间余额只基于已返回变化。",""]
    if abs(difference or 0) > 1e-8:
        lines += [f"{'已知变动与期末差' if partial else '总额不闭合，差'} {format_value(difference)}，未补齐。",""]
    lines += ["| 项目 | 增减 | 起点 | 到达余额 |", "| --- | ---: | ---: | ---: |"]
    for label,delta,before,after,boundary in steps:
        sign = "+" if delta>0 and not boundary else ""
        lines.append(f"| {label_text(label)} | {sign}{format_value(delta)} | {format_value(before)} | {format_value(after)} |")
    return lines+[""],True
