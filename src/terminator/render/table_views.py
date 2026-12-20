from decimal import Decimal, ROUND_HALF_UP, localcontext
from math import isfinite
import json
import re

from .table_rows import table_cell


def number(value):
    return type(value) in (int, float) and isfinite(value)


def display(value, *, signed=False, suffix="", money=False):
    if not number(value):
        return "—"
    with localcontext() as ctx:
        ctx.prec = 340
        rounded = Decimal(str(value)).quantize(Decimal(".01"), rounding=ROUND_HALF_UP)
    text = format(abs(rounded) if not rounded else rounded, ",.2f")
    if not money:
        text = text.rstrip("0").rstrip(".")
    return ("+" if signed and rounded > 0 else "") + text + suffix


def period(rows, options):
    mode = options.get("format")
    pct = mode == "percent"
    amount = mode == "money"
    groups = [("prev", "环比"), ("year", "同比")]
    if options.get("year_first"):
        groups.reverse()
    grouped_series = any(r.get("group") not in ("全部", None) for r in rows)
    labels = (["对象"] if grouped_series else []) + ["本期", "本期值"]
    for _, title in groups:
        if options.get("base", True):
            labels.extend([title + "基期", title + "基值"])
        if options.get("delta", True):
            labels.append(title + ("差值（百分点）" if pct else "差额"))
        labels.append(title + "增幅")
    result = []
    for row in rows:
        if not {"period", "value", "prev_state", "year_state"} <= row.keys():
            raise ValueError("同环比需要已对齐的周期对比结果")
        current = display(row["value"], suffix="%" if pct else "", money=amount)
        states = [s for s in (row.get("coverage"), row.get("state")) if s and s not in ("完整", "有值")]
        if states:
            current += "（" + "，".join(dict.fromkeys(states)) + "）"
        cells = ([row.get("group")] if grouped_series else []) + [row["period"], current]
        for prefix, _ in groups:
            if options.get("base", True):
                cells.extend([row.get(prefix + "_period"),
                              display(row.get(prefix + "_value"), suffix="%" if pct else "", money=amount)])
            if options.get("delta", True):
                cells.append(display(row.get(prefix + "_delta"), signed=True, money=amount))
            growth = display(row.get(prefix + "_pct"), signed=True, suffix="%")
            state = row[prefix + "_state"]
            cells.append(growth if state == "可比" else f"{growth}（{state}）")
        result.append(cells)
    return labels, result


def targets(rows, data, options):
    if data.get("direction") not in ("upper", "lower") or not isinstance(data.get("totals"), dict) or not isinstance(data.get("rows"), list):
        raise ValueError("目标对照需要目标达成结果及方向")
    if data.get("duplicate_keys"):
        raise ValueError("同一分组重复，无法核对目标，请先去重")
    upper = data["direction"] == "upper"
    labels = ["对象", "实际", "上限" if upper else "目标", "实际−目标", "达成率",
              "待降低" if upper else "待补", "状态", "单位"]
    def cells(name, row, total=False):
        a, b = row.get("actual"), row.get("target")
        valid = number(a) and number(b)
        gap = row.get("total_gap" if total else "gap")
        rate = row.get("total_rate" if total else "rate")
        status = ("缺实际与目标" if not number(a) and not number(b) else
                  "缺实际" if not number(a) else "缺目标" if not number(b) else
                  "缺少缺口" if not number(gap) else
                  ("零目标·未达" if gap else "零目标·达标") if not b else "未达" if gap else "达标" if upper or a == b else "超额")
        return [name, display(a), display(b), display(a-b, signed=True) if valid else "—",
                "不适用" if upper else display(rate*100, suffix="%") if valid and number(rate) and b else "不可算",
                display(gap) if valid else "—", status, row.get("unit") or options.get("unit")]
    result = [cells(r.get("group"), r) for r in rows]
    t = data["totals"]
    if result and options.get("total", True):
        units = {r.get("unit") for r in data["rows"] if r.get("unit")}
        unit = next(iter(units)) if len(units) == 1 else options.get("unit")
        if number(t.get("total_gap")) and len(units) <= 1 and not data.get("unit_conflict"):
            result.append(cells("总计（完整配对组）", dict(t, unit=unit), True))
        else:
            result.append(["总计", None, None, None, None, None, t.get("total_gap_status") or "无可比合计", None])
        if number(t.get("per_group_gap")) and t.get("complete") and len(units) <= 1 and not data.get("unit_conflict"):
            result.append(["逐组待改善", None, None, None, None, display(t["per_group_gap"]), "不抵消", unit])
    return labels, result


def grouped(rows, original, options, limit, keep_next=None):
    group, kind, name, value = (options.get(k) or default for k, default in (
        ("group", "region"), ("kind", "row_kind"), ("name", "store"), ("value", "amount")))
    if len({group, kind, name, value}) != 4:
        raise ValueError("分组、行类型、明细名称和数值需绑定不同列")
    groups, subs, totals = {}, {}, []
    details = {id(row) for row in rows}
    for row in original:
        role = table_cell(row, kind)
        parent = table_cell(row, group)
        if role in ("total", "总计"):
            totals.append(row)
            continue
        if type(parent) not in (str, int, float) or parent == "":
            raise ValueError("明细或小计缺少分组键")
        if role in ("subtotal", "小计"):
            if parent in subs:
                raise ValueError("同一组存在多个小计")
            subs[parent] = row
        elif role in ("detail", "明细"):
            if id(row) in details:
                groups.setdefault(parent, []).append(row)
        else:
            raise ValueError("需要明确的行类型 detail、subtotal 或 total")
    if len(totals) > 1:
        raise ValueError("来源包含重复总计")
    result = []
    top = int(options.get("top") or limit)
    if top <= 0:
        raise ValueError("组内行数必须大于零")
    for parent, items in groups.items():
        if limit <= 0:
            break
        if options.get("sort") != "source":
            sign = 1 if options.get("sort") == "asc" else -1
            def order(row):
                v = table_cell(row, value)
                return sign*v if number(v) else float("inf")
            items.sort(key=order)
        shown = items[:min(top, limit)]
        limit -= len(shown)
        for row in shown:
            result.append([parent, table_cell(row, name), display(table_cell(row, value))])
        if options.get("subtotal", True):
            if keep_next is not None:
                keep_next.append(len(result) - 1)
            result.append([parent, "小计（全组）", display(table_cell(subs[parent], value)) if parent in subs else "未提供"])
    if result and options.get("total", True):
        result.append(["全部", "总计（全量）", display(table_cell(totals[0], value)) if totals else "未提供"])
    return ["分组", "明细", "数值"], result



_MONTH = re.compile(r"(?!0000)[0-9]{4}-(?:0[1-9]|1[0-2])")


def joined_months(data, block, options):
    from terminator.analysis.metrics.result_contract import composition_coverage
    from terminator.analysis.metrics.standalone.pivot_matrix import MAX_PIVOT_CELLS, MAX_VISIBLE_COLUMNS, MAX_VISIBLE_ROWS

    marker = data.get("_join_view")
    try:
        shape = json.loads(marker) if isinstance(marker, str) and len(marker) <= 8_192 else None
    except ValueError:
        shape = None
    coverage = data.get("rowset_coverage")
    if (not isinstance(shape, dict) or not isinstance(coverage, dict) or coverage.get("rows") != "complete"
            or data.get("complete") is not True or composition_coverage(data, "rows") != "complete"):
        raise ValueError("按月展开需要完整的复合键关联结果，请重新取真实数据")
    if block.get("rows") not in (None, "", "rows") or "row_filter" in block or block.get("table_rank_window"):
        raise ValueError("按月展开仅读取完整关联行集 rows；取消正文行筛选或排名窗口")
    rows = data.get("rows")
    keys, known = shape.get("keys"), shape.get("measures")
    key = options.get("month_key")
    measures = options.get("month_measures")
    if (not isinstance(keys, (list, tuple)) or not 2 <= len(keys) <= 4 or key not in keys
            or not isinstance(known, list) or not isinstance(measures, list) or not 1 <= len(measures) <= 3
            or any(not isinstance(m, str) or m not in known for m in measures) or len(set(measures)) != len(measures)):
        raise ValueError("按月展开请选择一个已发布的月份键及 1–3 个关联度量")
    if not isinstance(rows, list):
        raise ValueError("未取得关联结果的实际 rows")
    objects = [k for k in keys if k != key]
    labels = {col.get("key"): str(col.get("label")) for col in block.get("columns") or []
              if isinstance(col, dict) and isinstance(col.get("key"), str) and col.get("label")}
    units = data.get("units") or {}
    periods, groups = set(), {}
    for number_in_source, row in enumerate(rows, 1):
        month = row.get(key) if isinstance(row, dict) else None
        if not isinstance(month, str) or not _MONTH.fullmatch(month):
            raise ValueError(f"关联结果第 {number_in_source} 行不是明确 YYYY-MM 月份；未猜测期间")
        identity = tuple(row.get(k) for k in objects)
        if any(not isinstance(v, str) or not v.strip() for v in identity):
            raise ValueError(f"关联结果第 {number_in_source} 行对象键缺失或非文本，不能旋转")
        if any(m not in row or row[m] is not None and not number(row[m]) for m in measures):
            raise ValueError(f"关联结果第 {number_in_source} 行缺少已选度量或值并非数值")
        monthly = groups.setdefault(identity, {})
        if month in monthly:
            raise ValueError(f"第 {monthly[month][0]} 和 {number_in_source} 行的对象月份键重复，未进行汇总")
        monthly[month] = (number_in_source, tuple(row[m] for m in measures))
        periods.add(month)
        width = len(periods) * len(measures)
        if width > MAX_VISIBLE_COLUMNS or len(groups) > MAX_VISIBLE_ROWS or width * len(groups) > MAX_PIVOT_CELLS:
            raise ValueError("按月展开的行列超出展示上限，请缩小上游范围或减少度量；未裁剪")
    if block.get("limit") is not None and not block.get("limit_unbounded") and len(groups) > int(block["limit"]):
        raise ValueError("正文行数上限不足以展示展开后的完整对象，请调高或选全部返回行；未裁剪")
    columns = [{"key": k, "label": labels.get(k, k)} for k in objects]
    generated = []
    for month in sorted(periods):
        for i, measure in enumerate(measures):
            column = f"_month_{month}_{measure}"
            label = month + " · " + labels.get(measure, measure)
            if units.get(measure):
                label += f"（{units[measure]}）"
            columns.append({"key": column, "label": label})
            generated.append((month, i, column))
    result = []
    for identity, monthly in sorted(groups.items()):
        row = dict(zip(objects, identity, strict=True))
        row.update({column: monthly[month][1][i] if month in monthly else None
                    for month, i, column in generated})
        result.append(row)
    return columns, result

def present(data, block, original, filtered, keep_next=None):
    cfg = block.get("table_view")
    if not isinstance(cfg, dict) or not cfg.get("mode"):
        return None
    if block.get("nested"):
        raise ValueError("对照列组仅支持普通表格")
    if cfg["mode"] == "join_months":
        return joined_months(data, block, cfg)
    if data.get("pivotSeries"):
        raise ValueError("对照列组仅支持普通表格")
    if block.get("rows") and not isinstance(table_cell(data, str(block["rows"])), list):
        raise ValueError("对照表缺少指定行集，请检查来源")
    limit = max(len(filtered), 1) if block.get("limit_unbounded") else int(block.get("limit") or 200)
    mode = cfg["mode"]
    if mode == "period":
        labels, rows = period(filtered[:limit], cfg)
    elif mode == "target":
        labels, rows = targets(filtered[:limit], data, cfg)
    elif mode == "groups":
        labels, rows = grouped(filtered, original, cfg, limit, keep_next)
    else:
        raise ValueError("未知表格展示方式")
    keys = [f"v{i}" for i in range(len(labels))]
    if mode == "groups":
        titles = {c.get("key"): c.get("label") for c in block.get("columns") or [] if isinstance(c, dict)}
        for i, (name, default) in enumerate((("group", "region"), ("name", "store"), ("value", "amount"))):
            field = cfg.get(name) or default
            if titles.get(field) and titles[field] != field:
                labels[i] = titles[field]
    return [dict(key=k, label=v) for k, v in zip(keys, labels)], [dict(zip(keys, row, strict=True)) for row in rows]
