"""Chart-only denominator calculations; see web/src/shareCharts.ts."""
from __future__ import annotations

from math import isfinite

from terminator.render.kpi_card import _name as name, _number as number, format_value
from terminator.render.table_rows import table_cell as cell


def partial_rows(data, count):
    flags = ("sum_other_doc_count", "doc_count_error_upper_bound", "_preview_coverage.other", "_preview_coverage.error")
    return data.get("truncated") is True or data.get("complete") is False or any(
        (number(cell(data, key)) or 0) > 0 for key in flags
    ) or (number(data.get("total_rows")) or 0) > count


def stack_shares(data, rows, label, group, value, limit):
    groups = set()
    buckets = {}
    bad = set()
    for row in rows:
        category = name(cell(row, label))
        if not category or not group:
            continue
        grouped = cell(row, group)
        pairs = [(p.get("key"), p.get("count")) for p in grouped if isinstance(p, dict)] if isinstance(grouped, list) else [
            (grouped, cell(row, value))]
        values = buckets.setdefault(category, {})
        for g, v in pairs:
            group_name, n = name(g), number(v)
            if not group_name or n is None or n < 0:
                bad.add(category)
                continue
            groups.add(group_name)
            values[group_name] = values.get(group_name, 0) + n
    items = []
    for label, values in (list(buckets.items())[:limit] if limit > 0 else buckets.items()):
        total = sum(values.values())
        problem = "有负值、缺值或无效数值，不适用" if label in bad or not isfinite(total) else "无基数" if not total else ""
        items.append((label, values, total, problem))
    raw_buckets = data.get("buckets") or ()
    nested_partial = any(
        isinstance(bucket, dict) and isinstance(nested := cell(bucket, group), dict)
        and partial_rows(nested, len(nested.get("buckets") or ()))
        for bucket in raw_buckets
    ) if isinstance(raw_buckets, (list, tuple)) else False
    return sorted(groups), items, partial_rows(data, len(rows)) or nested_partial


def donut_shares(data, rows, label, value, limit, shares, complete, total_field):
    by_name = {}
    for row in rows:
        key, n = name(cell(row, label)), number(cell(row, value))
        if not key or n is None or n < 0:
            return dict(problem="含负值、缺值或无效分类，无法绘环", items=[], center=None, partial=True)
        by_name[key] = by_name.get(key, 0) + n
    all_items = sorted(((k, v) for k, v in by_name.items() if v > 0), key=lambda p: -p[1])
    all_sum = sum(n for _, n in all_items)
    if not all_sum or not isfinite(all_sum):
        return dict(problem="暂无正数，无法计算占比", items=[], center=None, partial=False)
    explicit = number(cell(data, total_field)) if total_field else None
    center = None if shares else explicit if total_field else all_sum if complete and not partial_rows(data, len(rows)) else None
    denom = 100 if shares else center if center is not None else all_sum
    tolerance = max(.01, len(all_items) * .005) if shares else 1e-8
    if denom <= 0 or all_sum > denom + tolerance:
        return dict(problem="分项超过所用全量，请核对口径", items=[], center=None, partial=True)
    shown = all_items[:limit] if limit > 0 else all_items
    items = [(k, v, v / denom * 100, False) for k, v in shown]
    remaining = denom - sum(v for _, v in shown)
    if remaining > tolerance:
        key, i = "其余", 1
        while key in by_name:
            key = "其余（未展示）" if i == 1 else f"其余（未展示 {i}）"
            i += 1
        items.append((key, remaining, remaining / denom * 100, True))
    return dict(problem="", items=items, center=center, partial=not shares and center is None)


def chart_data(data, block):
    rows_key = block.get("rows") or next((key for key, rows in data.items() if isinstance(rows, list)
                                         and any(isinstance(row, dict) for row in rows)
                                         and all(row is None or isinstance(row, dict) for row in rows)), "rows")
    rows = data.get(rows_key) or ()
    if isinstance(rows, dict):
        rows = [{"key": k, "count": v} for k, v in rows.items()]
    rows = [r for r in rows if isinstance(r, dict)] if isinstance(rows, (list, tuple)) else []
    opts = block.get("chart_options") or {}
    limit = number(block.get("limit"))
    return rows, opts, max(0, int(limit or 0))


def label_text(s):
    from html import escape
    return escape(" ".join(str(s).split())).replace("|", "｜").replace("[", "［").replace("]", "］")


def describe(data, block):
    rows, opts, limit = chart_data(data, block)
    title = label_text(block.get("title") or "构成占比")
    label, value = block.get("label", "key"), block.get("value", "count")
    lines = [f"**{title}**", ""]
    if isinstance(value, list):
        if len(value) != 1:
            return lines + ["请选择一个可加的数值字段。", ""], False
        value = str(value[0])
    if block["chart_type"] == "stack_pct":
        groups, items, partial = stack_shares(data, rows, label, block.get("group") or "", value, limit)
        if partial:
            lines += ["数据可能截断，以下为可用分项的构成，不代表全量。", ""]
        if not items:
            return lines + ["请配置类别、系列和可加数值。", ""], False
        lines += ["| 类别 | 系列 | 原数 | 组内总数 | 占比 |", "| --- | --- | ---: | ---: | ---: |"]
        for key, values, total, problem in items:
            if problem:
                lines.append(f"| {label_text(key)} | {problem} | — | — | — |")
            else:
                for group in groups:
                    if group not in values:
                        continue
                    n = values[group]
                    lines.append(f"| {label_text(key)} | {label_text(group)} | {format_value(n)} | {format_value(total)} | {format_value(n/total*100)}% |")
        return lines + [""], any(not x[3] for x in items)
    shares = value == "share_pct" or opts.get("donut_basis") == "percent"
    shape = donut_shares(data, rows, label, value, limit, shares, opts.get("donut_complete") is True, opts.get("donut_total") or "")
    if shape["problem"]:
        return lines + [shape["problem"], ""], False
    center = shape["center"]
    lines += ["仅有全体占比，原始总量未知。" if shares else
              "全量未知；仅按已返回数据计算构成。" if center is None else
              f"总量：{format_value(center)}{label_text(opts.get('unit') or block.get('unit') or '')}", ""]
    lines += ["| 类别 | 占比 |", "| --- | ---: |"] if shares else ["| 类别 | 数值 | 占比 |", "| --- | ---: | ---: |"]
    for key, value, share, _ in shape["items"]:
        value_cell = "" if shares else f" {format_value(value)} |"
        lines.append(f"| {label_text(key)} |{value_cell} {format_value(share)}% |")
    return lines + [""], True


def chart_details(spec, raw):
    import json
    from urllib.parse import unquote
    from terminator.render.renderers_core import _find_metric_data

    fields = [s.strip() for s in spec.removeprefix("[图表]").strip().split("|")]
    if len(fields) < 8 or fields[4] != "share_chart":
        return []
    try:
        cfg = json.loads(unquote(next(f[12:] for f in fields[7:] if f.startswith("share_chart="))))
        data = _find_metric_data(raw, fields[0])
        lines, _ = describe(data, cfg)
        return lines[2:]
    except (StopIteration, TypeError, ValueError, KeyError, AttributeError):
        return []
