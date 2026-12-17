"""Leaf-only aggregation shared by optional hierarchy charts and report output."""
from __future__ import annotations

import json
from math import isfinite

from terminator.render.kpi_card import _name as name, _number as number, format_value
from terminator.render.share_charts import chart_data, label_text, partial_rows
from terminator.render.table_rows import table_cell as cell


def path_label(value):
    return "未分类（空值）" if value is None else value


def _mark(value):
    return str(value).lower() if isinstance(value,bool) else name(value)


def hierarchy(data, cfg):
    depth = 3 if cfg.get("chart_type") == "sunburst" else 2
    keys = [name(cfg.get(k)) for k in ("hier_parent","hier_child","hier_leaf")][:depth]
    value = name(cfg.get("hier_value"))
    mark_field, mark_value = name(cfg.get("hier_mark_field")), _mark(cfg.get("hier_mark_value")) or "subtotal"
    if not all(keys) or len(set(keys)) != depth or not value:
        return {"problem":"请选择互不相同的层级字段和一个非负可加数值"}
    rows, _, _ = chart_data(data,cfg)
    root = {"path":(),"value":0,"children":{}}
    subtotal = invalid = zero = blanks = 0
    for row in rows:
        if mark_field and _mark(cell(row,mark_field)) == mark_value:
            subtotal += 1
            continue
        n = number(cell(row,value))
        if n is None or n < 0:
            invalid += 1
            continue
        if not n:
            zero += 1
        path = tuple(name(cell(row,key)) or None for key in keys)
        if None in path:
            blanks += 1
        node = root
        node["value"] += n
        for p in path:
            next_node = node["children"].setdefault(p,{"path":(*node["path"],p),"value":0,"children":{}})
            next_node["value"] += n
            node = next_node
    if not isfinite(root["value"]):
        return {"problem":"汇总超出可表示范围"}

    def plain(node,parent):
        path = node["path"]
        return dict(path=path, id=json.dumps(path,ensure_ascii=False), name=path_label(path[-1]) if path else "全图",
                    value=node["value"],parent=parent,children=[plain(x,node["value"]) for x in node["children"].values()])

    return dict(problem="",root=plain(root,root["value"]),subtotal=subtotal,invalid=invalid,zero=zero,blanks=blanks,
                partial=partial_rows(data,len(rows)) or (number(data.get("rows_omitted")) or 0)>0)


def describe(data, config):
    model = hierarchy(data,config)
    lines = [f"**{label_text(config.get('title') or '层级构成')}**",""]
    if model["problem"]:
        return lines + [model["problem"],""], False
    root = model["root"]
    total = root["value"]
    lines += [f"{'已返回部分合计' if model['partial'] else '所选数据合计'}：{format_value(total)}。"
              f"已排除小计 {model['subtotal']} 行、负值或无效值 {model['invalid']} 行；"
              f"零值 {model['zero']} 行不占面积；空路径成员 {model['blanks']} 行归入未分类。",""]
    if model["partial"]:
        lines += ["结果有截断；比例分母仅为已返回的可加叶子，不代表源数据全量。",""]
    lines += [f"| 完整路径 | 值 | 占父级 | {'占已返回' if model['partial'] else '占全体'} |",
              "| --- | ---: | ---: | ---: |"]

    def pct(n,d):
        return f"{format_value(n/d*100)}%" if d else "—"

    def walk(node):
        for child in node["children"]:
            title = " / ".join(label_text(path_label(p)) for p in child["path"])
            n = child["value"]
            lines.append(f"| {title} | {format_value(n)} | {pct(n,child['parent'])} | {pct(n,total)} |")
            walk(child)
    walk(root)
    return lines+[""],total>0
