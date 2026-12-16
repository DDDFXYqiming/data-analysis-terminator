"""Scatter/bubble charts preserve observations rather than pivoting by X."""
from __future__ import annotations

from collections import Counter
from math import sqrt

from terminator.render.kpi_card import _name as name, _number as number, format_value
from terminator.render.share_charts import chart_data, label_text
from terminator.render.table_rows import table_cell as cell


def collect_pairs(data, cfg):
    rows, _opts, _ = chart_data(data, cfg)
    xkey, ykey, group, identifier, size = (name(cfg.get(k)) for k in
        ("scatter_x", "scatter_y", "scatter_group", "scatter_id", "scatter_size"))
    points = []
    rejected = 0
    repeats = Counter()
    for row in rows:
        x, y = number(cell(row, xkey)), number(cell(row, ykey))
        if x is None or y is None:
            rejected += 1
            continue
        points.append((x, y, name(cell(row, identifier)) if identifier else "",
                       name(cell(row, group)) or "未分组" if group else "样本",
                       number(cell(row, size)) if size else None))
        repeats[x, y] += 1
    limit = min(2000, max(1, int(number(cfg.get("limit")) or 2000)))
    shown = [(*point, repeats[point[:2]]) for point in points[:limit]]
    maximum = max((point[4] or 0 for point in points), default=0)
    explicit = number(cfg.get("scatter_size_cap")) or 0
    scale = min(explicit, maximum) if explicit > 0 else maximum
    clipped = sum(1 for p in shown if (p[4] or 0) > scale) if scale > 0 else 0
    return shown, len(points), rejected, bool(size), scale, clipped


def describe_pairs(data, cfg):
    title = label_text(cfg.get("title") or "逐行散点")
    lines = [f"**{title}**", ""]
    x, y = name(cfg.get("scatter_x")), name(cfg.get("scatter_y"))
    if not x or not y or x == y:
        return lines + ["请选择两个不同的数值字段作为 X、Y。", ""], False
    rows, accepted, rejected, sized, scale, clipped = collect_pairs(data, cfg)
    lines.extend([f"有效配对 {accepted} 行；排除 {rejected} 行；按输入顺序展示前 {len(rows)} 行。", ""])
    if not rows:
        return lines, False
    if sized:
        missing = sum(p[4] is None for p in rows)
        negative = sum(p[4] is not None and p[4] < 0 for p in rows)
        lines += [f"面积按正数原值编码，尺度上限 {format_value(scale)}{label_text(cfg.get('scatter_unit') or '')}"
                  f"；截顶 {clipped} 处；大小缺失 {missing} 行，负值 {negative} 行。"
                  "空心圆为零，空心菱形为缺失，实心菱形为负值。", ""]
    lines.extend([f"| {label_text(x)} | {label_text(y)} | 样本 | 分组 | 大小 | 同坐标条数 |",
                  "| ---: | ---: | --- | --- | ---: | ---: |"])
    for x, y, identifier, group, size, overlap in rows:
        size_text = label_text(format_value(size) + ("（负值，不编码）" if size is not None and size < 0 else "")) if sized else "—"
        lines.append(f"| {format_value(x)} | {format_value(y)} | {label_text(identifier) or '—'} | {label_text(group)} | {size_text} | {overlap} |")
    return lines + [""], True


def diameter(value, scale):
    if value is None or value <= 0 or scale <= 0:
        return 7
    return max(1.5, 36 * sqrt(min(value, scale) / scale))
