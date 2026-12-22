from __future__ import annotations

from decimal import ROUND_HALF_UP, Decimal, localcontext
from math import isfinite
from pathlib import Path
from typing import Any, Sequence

from terminator.logger import get_logger

logger = get_logger()


_FONT_CANDIDATES = ["Microsoft YaHei", "SimHei", "PingFang SC", "Noto Sans CJK SC", "WenQuanYi Zen Hei", "Arial Unicode MS"]

_DEFAULT_PRIMARY = "#2563eb"


def _is_hex_color(value: str) -> bool:
    text = (value or "").strip()
    if not text.startswith("#"):
        return False
    body = text[1:]
    if len(body) not in (3, 6):
        return False
    return all(ch in "0123456789abcdefABCDEF" for ch in body)


_GROUP_COLORS = ("#0e9384", "#b8791e", "#9a4040", "#868a97", "#8147b5", "#217da8", "#61742a", "#c44882", "#735043", "#33475f", "#9b8319", "#527eb0")

def _series_palette(primary: str, rest: Sequence[str]) -> list[str]:
    head = primary if _is_hex_color(primary) else _DEFAULT_PRIMARY
    tail = [c for c in rest if c.lower() != head.lower()]
    return [head, *tail]

def _pyplot():
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    plt.rcParams["font.sans-serif"] = _FONT_CANDIDATES
    plt.rcParams["axes.unicode_minus"] = False
    return plt

def _plain_ticks(ax, axis: str = "y") -> None:
    from matplotlib.ticker import FuncFormatter

    target = ax.xaxis if axis == "x" else ax.yaxis
    target.set_major_formatter(FuncFormatter(
        lambda value, _pos: "{:,}".format(int(value)) if float(value).is_integer() else ("%.2f" % value)
    ))


def _short_label(text: object, limit: int = 10) -> str:
    label = str(text)
    return label if len(label) <= limit else label[: limit - 1] + "…"

def _number_format(values: Sequence[float]):
    peak = max([abs(float(value)) for value in values] or [0.0])
    if peak < 10:
        return lambda value: "{:,.2f}".format(value)
    if peak < 100:
        return lambda value: "{:,.1f}".format(value)
    return lambda value: "{:,.0f}".format(value)


def _out(out_dir: Path, name: str) -> Path:
    out_dir.mkdir(parents=True, exist_ok=True)
    return out_dir / ("%s.png" % name)

def pie(
    labels: Sequence[str],
    values: Sequence[float],
    title: str,
    out_dir: Path,
    name: str = "pie",
    min_share: float = 0.0,
    legend: bool = False,
    label_min_share: float = 0.02,
    unit: str = "条",
    percent_values: bool = False,
    share_pct: bool = False,
    preserve_order: bool = False,
    primary: str = "",
) -> str:
    plt = _pyplot()
    pairs = [(str(label), float(value)) for label, value in zip(labels, values) if float(value) > 0]
    if not preserve_order:
        pairs.sort(key=lambda item: -item[1])
    total = sum(value for _, value in pairs)
    remainder = None
    if share_pct and unit == "%" and values and all(value >= 0 for value in values):
        gap = 100 - total
        if gap > max(0.01, len(values) * 0.005) + 1e-9:
            label = "其余"
            index = 1
            while label in labels:
                label = "其余（未展示）" if index == 1 else f"其余（未展示 {index}）"
                index += 1
            remainder = (label, round(gap, 2))
            total += remainder[1]
    total = total or 1.0
    if 0 < min_share < 1:
        kept = [item for item in pairs if item[1] / total >= min_share]
        merged = [item for item in pairs if item[1] / total < min_share]
        if merged:
            kept.append(("其他（%d类）" % len(merged), sum(value for _, value in merged)))
        pairs = kept
    if remainder is not None:
        pairs.append(remainder)
    if not pairs:
        return ""
    names = [label for label, _ in pairs]
    sizes = [value for _, value in pairs]
    shares = [value / total for value in sizes]
    fig, ax = plt.subplots(figsize=(7.6, 4.0) if legend else (6.2, 3.6), dpi=300)
    palette = _series_palette(primary, ["#94a3b8", "#f59e0b", "#10b981", "#ef4444", "#8b5cf6", "#14b8a6", "#64748b"])
    colors = [palette[index % len(palette)] for index in range(len(sizes))]
    if remainder is not None:
        colors[-1] = "#b4b8c1"
    digits = 2 if share_pct else 1
    wedges, _texts, autotexts = ax.pie(
        sizes,
        labels=None if legend else [name if share >= label_min_share else "" for name, share in zip(names, shares)],
        autopct=(lambda _pct: "") if percent_values else lambda pct: ("%1.1f%%" % pct) if pct >= label_min_share * 100 else "",
        startangle=90,
        counterclock=False,
        colors=colors,
        textprops={"fontsize": 9},
        wedgeprops={"linewidth": 0.6, "edgecolor": "white"},
    )
    for text, value, share in zip(autotexts, sizes, shares):
        text.set_fontsize(8)
        if percent_values:
            text.set_text(f"{value:.{digits}f}{unit}" if share >= label_min_share else "")
    if legend:
        entries = [
            f"{name} {value:.{digits}f}{unit}" if percent_values else f"{name} {value:,.0f}{unit}（{share:.1%}）"
            for name, value, share in zip(names, sizes, shares)
        ]
        ax.legend(
            wedges,
            entries,
            loc="center left",
            bbox_to_anchor=(1.02, 0.5),
            fontsize=8,
            frameon=False,
            handlelength=1.0,
        )
    ax.set_title(title, fontsize=11)
    ax.axis("equal")
    path = _out(out_dir, name)
    fig.tight_layout()
    fig.savefig(path, bbox_inches="tight")
    plt.close(fig)
    return str(path)

def _line_value_label(value: float, unit: str) -> str:
    # Match the canvas's grouped numeric label (up to three decimals), rather
    # than rounding large values to integer ticks or changing the plot values.
    with localcontext() as context:
        context.prec = 320
        rounded = Decimal(str(value)).quantize(Decimal(".001"), rounding=ROUND_HALF_UP)
    return format(rounded, ",f").rstrip("0").rstrip(".") + unit


def _facet_line(labels, series, out_dir, name, caption, scale, marks, primary, unit, width_cm=None, selected=()):
    import math

    plt = _pyplot()
    count = len(series)
    columns = 1 if count == 1 or (width_cm is not None and width_cm < 10) else 3 if count > 6 else 2
    rows = math.ceil(count / columns)
    width = min(9, max(3.4, (width_cm or 19) / 2.54))
    shared = scale == "shared"
    fig, axes = plt.subplots(rows, columns, figsize=(width, rows * 2.35), dpi=240,
                            sharey=shared, squeeze=False)
    colors = _series_palette(primary, _GROUP_COLORS)
    for i, (group, values) in enumerate(series.items()):
        ax = axes.flat[i]
        ax.plot(labels, values, color=colors[i % len(colors)], marker="o", label=group, linewidth=1.4, markersize=2.6)
        ax.set_title(group, fontsize=9)
        ax.set_ylabel(caption, fontsize=7)
        ax.tick_params(axis="both", labelsize=7)
        ax.tick_params(axis="x", labelrotation=25 if len(labels) > 4 or any(len(s) > 8 for s in labels) else 0)
        if len(labels) > 8:
            step = math.ceil(len(labels) / 8)
            ax.set_xticks(sorted({*range(0, len(labels), step), len(labels) - 1}))
        ax.grid(axis="y", color="#e2e8f0", linewidth=.5)
        ax.margins(y=.22)
        known = [i for i, n in enumerate(values) if isfinite(n)]
        marked = set()
        if known and marks == "extrema":
            marked.update((min(known, key=values.__getitem__), max(known, key=values.__getitem__)))
        if marks in ("latest", "latest_change") and known and known[-1] == len(values) - 1:
            marked.add(known[-1])
        exact = {labels.index(m["label"]): m for m in selected
                 if m["series"] == group and m["label"] in labels and isfinite(values[labels.index(m["label"])])}
        for k in sorted(marked | exact.keys()):
            label = _line_value_label(values[k], unit)
            if k in exact:
                mark = exact[k]
                _chart_mark(ax, k, values[k], mark["number"])
                change = mark.get("change")
                if type(change) in (int, float) and isfinite(change):
                    label += " · " + _line_value_label(change, "%")
                direction = 1 if k == 0 else -1 if k >= len(labels) - 1 else 0
                ax.annotate(label, (k, values[k]), textcoords="offset points", xytext=(5*direction, 8),
                            ha={1: "left", -1: "right", 0: "center"}[direction],
                            fontsize=8, annotation_clip=False)
                continue
            if marks == "latest_change":
                prior = values[k-1] if k else float("nan")
                if isfinite(prior) and prior > 0:
                    label += f"（环比 {(values[k] / prior - 1) * 100:+.1f}%）"
                else:
                    label += "（环比无基数）"
            ax.annotate(label, (k, values[k]), textcoords="offset points", xytext=(0, 5),
                        ha="center", fontsize=6.5)
    for i in range(count, rows * columns):
        axes.flat[i].set_visible(False)
    fig.suptitle("共享量轴" if shared else "各分面独立量轴", fontsize=8)
    fig.tight_layout()
    path = _out(out_dir, name)
    fig.savefig(path, bbox_inches="tight")
    plt.close(fig)
    return str(path)


def _chart_mark(ax, x, y, number):
    ax.scatter([x], [y], s=74, color="#a21d45", zorder=7, marker="D", clip_on=False)
    ax.annotate(str(number), (x, y), fontsize=6, color="white", ha="center", va="center", zorder=8, annotation_clip=False)


def line(
    x: Sequence[str],
    series: dict[str, Sequence[float]],
    title: str,
    out_dir: Path,
    name: str = "line",
    ylabel: str = "数量",
    annotate_x: Sequence[str] = (),
    anomaly_points: Sequence[tuple[str, float, str]] = (),
    primary: str = "",
    grouped: bool = False,
    width_cm: float | None = None,
    show_values: bool = False,
    unit: str = "",
    category_label: str = "",
    point_marks: Sequence[tuple[str, int]] = (),
) -> str:
    plt = _pyplot()
    size = (7.2, 3.4)
    if width_cm and width_cm < 14:
        size = (max(2.7, width_cm / 2.54), max(2.3, size[1] * .73))
    fig, ax = plt.subplots(figsize=size, dpi=300)
    colors = _series_palette(primary, _GROUP_COLORS if grouped else ["#e11d48", "#f59e0b", "#10b981"])
    for idx, (label, values) in enumerate(series.items()):
        ax.plot(list(x), list(values), marker="o", markersize=2.5, linewidth=1.4, label=label, color=colors[idx % len(colors)])
        if show_values:
            for position, value in enumerate(values):
                if value is None or not isfinite(value):
                    continue
                ax.annotate(_line_value_label(float(value), unit), (position, value),
                            textcoords="offset points", xytext=(0, 5), fontsize=6.5,
                            ha="center", va="bottom", color="#1f2937")
    if show_values:
        ax.margins(y=0.14)
    for mark in annotate_x:
        if mark in list(x):
            ax.axvline(list(x).index(mark), color="#94a3b8", linestyle="--", linewidth=0.8)
    positions = {str(label): index for index, label in enumerate(list(x))}
    unique: dict[str, tuple[str, float, str]] = {}
    for label, value, note in anomaly_points:
        key = str(label)
        if key not in positions:
            continue
        if key not in unique or abs(value) < abs(unique[key][1]):
            unique[key] = (key, value, note)
    for order, point in enumerate(list(unique.values())[:3]):
        label, value, note = point
        ax.scatter([positions[label]], [value], s=42, color="#e11d48", zorder=5, marker="^")
        offset = 10 + order * 14
        ax.annotate(
            note,
            (positions[label], value),
            textcoords="offset points",
            xytext=(0, offset),
            fontsize=7,
            color="#e11d48",
            ha="center",
            arrowprops={"arrowstyle": "-", "color": "#e11d48", "linewidth": 0.6},
        )
    if len(series) == 1:
        values = next(iter(series.values()))
        for key, number in point_marks:
            if key in positions and isfinite(values[positions[key]]):
                _chart_mark(ax, positions[key], values[positions[key]], number)
    if category_label:
        ax.set_xlabel(category_label, fontsize=9)
    ax.set_title(title, fontsize=11)
    ax.set_ylabel("" if not title and ylabel == "数量" else ylabel, fontsize=9)
    if len(series) > 1:
        ax.legend(fontsize=8, frameon=False)
    _plain_ticks(ax)
    ax.grid(axis="y", linestyle=":", linewidth=0.6, color="#cbd5e1")
    step = max(1, (len(x) + (5 if width_cm else 11)) // (6 if width_cm else 12))
    ax.set_xticks(list(range(0, len(list(x)), step)))
    ax.set_xticklabels(list(x)[::step], rotation=45, ha="right", fontsize=7.5)
    path = _out(out_dir, name)
    fig.tight_layout()
    fig.savefig(path, bbox_inches="tight")
    plt.close(fig)
    return str(path)

def _kpi_spark(points, out_dir, name, primary, marker):
    plt = _pyplot()
    fig, ax = plt.subplots(figsize=(3.8, .74), dpi=180)
    color = _series_palette(primary, [])[0]
    steps = list(range(len(points)))
    values = [float("nan") if v is None else v for _, v in points]
    ax.plot(steps, values, color=color, linewidth=1.4, marker="o", markersize=3)
    if marker and points[-1][1] is not None:
        ax.plot(steps[-1], values[-1], linestyle="none", marker="o", markersize=5,
                markeredgecolor=color, markerfacecolor="white")
    ax.set_xlim(-.25, max(.25, len(points) - .75))
    ax.axis("off")
    path = _out(out_dir, name)
    fig.savefig(path, bbox_inches="tight", pad_inches=.04)
    plt.close(fig)
    return str(path)


def _bullet_chart(data, cfg, out_dir, name, primary):
    from terminator.render.bullet_charts import bullet

    model=bullet(data,cfg)
    bars=model["bars"]
    if not bars:
        return ""
    color=_series_palette(cfg.get("color") or primary or "#4f46c8",[])[0]
    plt=_pyplot()
    fig,ax=plt.subplots(figsize=(7.1,min(16,max(2.1,len(bars)*.35+.95))),dpi=210)
    for y,b in enumerate(bars):
        if b["lo"] is not None:
            ax.barh(y,b["hi"]-b["lo"],left=b["lo"],height=.75,color=color,alpha=.15)
        if b["actual"] is not None:
            ax.barh(y,b["actual"],height=.30,color=color)
            if b["actual"]==0:
                ax.vlines(0,y-.10,y+.10,color=color,linewidth=2)
        if b["target"] is not None:
            ax.vlines(b["target"],y-.35,y+.35,color="#20243a",linewidth=1.6)
    span=model["max"]-model["min"] or 1
    ax.set_xlim(model["min"]-span*.025,model["max"]+span*.025)
    ax.set_ylim(len(bars)-.5,-.5)
    ax.set_yticks(range(len(bars)),[b["name"] for b in bars],fontsize=8)
    ax.set_xlabel("共同数轴"+("（"+model["unit"]+"）" if model["unit"] else ""))
    ax.grid(axis="x",alpha=.18)
    fig.tight_layout()
    path=_out(out_dir,name)
    fig.savefig(path,bbox_inches="tight",pad_inches=.1)
    plt.close(fig)
    return str(path)


def _state_grid(data, cfg, out_dir, name, primary):
    from matplotlib.colors import to_rgb
    from matplotlib.patches import Rectangle
    from terminator.render.state_grids import calendar, cohort

    is_cal=cfg["chart_type"]=="calendar"
    grid=calendar(data,cfg) if is_cal else cohort(data,cfg)
    body, headers=grid["body"],grid["headers"]
    if not body or len(body)>16 or len(headers)>12:
        return ""
    plt=_pyplot()
    fig, ax=plt.subplots(figsize=(max(6.5, min(10,len(headers)*.85+1.4)),len(body)*.46+.68),dpi=210)
    color=to_rgb(_series_palette(cfg.get("color") or primary or "#4f46c8",[])[0])
    for y,row in enumerate(body):
        for x,c in enumerate(row["cells"]):
            st,v=c["state"],c["value"]
            if st=="outside":
                continue
            face, edge,hatch,ls="#fff","#d4dae3",None,"-"
            if st=="observed":
                span=grid["high"]-grid["low"]
                t=.09+.24*(v-grid["low"])/span if span>0 else .09 if v==0 else .23
                face=tuple(s*t+1-t for s in color)
            elif st=="pending":
                face,hatch="#f7f8fa","///"
            else:
                ls="--"
            ax.add_patch(Rectangle((x-.46,y-.43),.92,.86,facecolor=face,edgecolor=edge,linewidth=.6,linestyle=ls,hatch=hatch))
            sub=c.get("sub")
            if sub:
                ax.text(x,y-.14 if is_cal else y+.17,sub[5:] if is_cal else sub,ha="center",va="center",fontsize=6,color="#49515e")
            ax.text(x,y+.17 if is_cal else y-.14 if sub else y,c["label"],ha="center",va="center",fontsize=7,color="#20243a")
    ax.set_xlim(-.5,len(headers)-.5)
    ax.set_ylim(len(body)-.5,-.5)
    ax.set_xticks(range(len(headers)),headers,fontsize=7)
    ax.set_yticks(range(len(body)),[r["name"] for r in body],fontsize=7)
    ax.xaxis.tick_top()
    ax.tick_params(length=0)
    for spine in ax.spines.values():
        spine.set_visible(False)
    fig.tight_layout()
    path=_out(out_dir,name)
    fig.savefig(path,bbox_inches="tight",pad_inches=.09)
    plt.close(fig)
    return str(path)


def _distribution_chart(data, cfg, out_dir, name, primary):
    from terminator.render.distribution_charts import boxplot, histogram

    hist = cfg["chart_type"] == "histogram"
    model = histogram(data, cfg) if hist else boxplot(data, cfg)
    if model["problem"] or not model.get("bins" if hist else "groups"):
        return ""
    plt = _pyplot()
    fig, ax = plt.subplots(figsize=(7.1, 4.1), dpi=210)
    color, special = _series_palette(cfg.get("color") or primary or "#3b32f9", _GROUP_COLORS)[:2]
    unit = "（"+model["unit"]+"）" if model["unit"] else ""
    if hist:
        bins = model["bins"]
        ax.bar([b["a"] for b in bins], [b["n"] for b in bins], width=[b["b"]-b["a"] for b in bins],
               align="edge", color=color, edgecolor="white", linewidth=.8)
        ax.set_xlim(bins[0]["a"], bins[-1]["b"])
        ax.set_ylim(bottom=0)
        ax.set_xlabel("数值"+unit)
        ax.set_ylabel("频数")
        from matplotlib.ticker import MaxNLocator
        ax.yaxis.set_major_locator(MaxNLocator(integer=True))
    else:
        boxes=[]
        for group in model["groups"]:
            low,q1,mid,q3,high=group["stats"]
            boxes.append(dict(label=group["name"],whislo=low,q1=q1,med=mid,q3=q3,whishi=high,fliers=group["out"]))
        ax.bxp(boxes, showfliers=True, patch_artist=True,
               boxprops={"edgecolor":color,"facecolor":"#f2f5ff"},medianprops={"color":color,"linewidth":1.8},
               capprops={"color":color},whiskerprops={"color":color},
               flierprops={"marker":"o","markerfacecolor":special,"markeredgecolor":special,"markersize":4})
        ax.set_ylabel("数值"+unit)
        labels=ax.get_xticklabels()
        for i,tick in enumerate(labels):
            if i % max(1,(len(labels)+11)//12):
                tick.set_visible(False)
            if len(labels)>6:
                tick.set_rotation(30)
                tick.set_ha("right")
    ax.grid(axis="y",alpha=.15)
    fig.tight_layout()
    path = _out(out_dir, name)
    fig.savefig(path, bbox_inches="tight", pad_inches=.10)
    plt.close(fig)
    return str(path)


def _mixed_chart(data, cfg, out_dir, name, primary):
    from matplotlib.ticker import PercentFormatter
    from terminator.render.mixed_charts import mixed

    model = mixed(data, cfg)
    if not model["labels"]:
        return ""
    plt = _pyplot()
    fig, left = plt.subplots(figsize=(7.1, 4.1), dpi=210)
    axes = [left, left.twinx()]
    colors = _series_palette(cfg.get("color") or primary or "#3b32f9", _GROUP_COLORS)
    positions = range(len(model["labels"]))
    handles = []
    for side, ax in enumerate(axes):
        assigned = [s for s in model["series"] if s["axis"] == side]
        if not assigned:
            ax.yaxis.set_visible(False)
            continue
        ax.set_ylabel(assigned[0]["unit"] or " / ".join(s["field"] for s in assigned))
        if assigned[0]["percent"]:
            ax.yaxis.set_major_formatter(PercentFormatter(xmax=100))
    bar_series = [s for s in model["series"] if s["kind"] == "bar"]
    for i, series in enumerate(model["series"]):
        ax = axes[series["axis"]]
        label = series["field"]
        if series["kind"] == "bar":
            w = .62 / len(bar_series)
            offset = (bar_series.index(series) - (len(bar_series) - 1) / 2) * w
            vals = [(x + offset, y) for x, y in zip(positions, series["values"]) if y is not None]
            if vals:
                handles.append(ax.bar([v[0] for v in vals], [v[1] for v in vals], width=w, color=colors[i], label=label))
        elif any(y is not None for y in series["values"]):
            ys = [float("nan") if y is None else y for y in series["values"]]
            handles.extend(ax.plot(positions, ys, color=colors[i], marker="o", markersize=3, label=label))
            if cfg["chart_type"] == "pareto" and model["threshold"] is not None:
                ax.axhline(model["threshold"], color=colors[i], linestyle="--", linewidth=.8)
                cross = model["cross"]
                if cross >= 0:
                    ax.scatter(cross, ys[cross], edgecolor=colors[i], facecolor="white", zorder=5)
    for side, ax in enumerate(axes):
        assigned = [s for s in model["series"] if s["axis"] == side]
        if not assigned:
            continue
        if assigned[0]["percent"] and (cfg["chart_type"] == "pareto" or cfg.get("mixed_fixed_percent") is True):
            ax.set_ylim(0, 100)
        elif any(s["kind"] == "bar" for s in assigned):
            lower, upper = ax.get_ylim()
            ax.set_ylim(min(lower, 0), max(upper, 0))
    step = max(1, (len(model["labels"]) + 11) // 12)
    left.set_xticks(list(positions)[::step], model["labels"][::step], rotation=30 if len(model["labels"]) > 6 else 0, ha="right" if len(model["labels"]) > 6 else "center")
    left.grid(axis="y", alpha=.15)
    if handles:
        left.legend(handles=handles, loc="upper left", frameon=False)
    fig.tight_layout()
    path = _out(out_dir, name)
    fig.savefig(path, bbox_inches="tight", pad_inches=.10)
    plt.close(fig)
    return str(path)


def _hierarchy_chart(data, cfg, out_dir, name, primary):
    from matplotlib.patches import Rectangle, Wedge
    from terminator.render.hierarchy_charts import hierarchy, format_value

    model = hierarchy(data,cfg)
    root = model.get("root")
    if not root or not root["value"]:
        return ""
    plt = _pyplot()
    fig, ax = plt.subplots(figsize=(7.1, 4.1), dpi=210)
    colors = _series_palette(cfg.get("color") or primary or "#3b32f9", _GROUP_COLORS)
    total = root["value"]
    radial = cfg.get("chart_type") == "sunburst"
    if radial:
        from math import cos, radians, sin

        def draw_radial(node,a,b,level,color):
            ax.add_patch(Wedge((0,0),level/3, a,b,width=1/3,facecolor=color,
                               edgecolor="white",linewidth=1,alpha=(.95 if level==1 else .8 if level==2 else .65)))
            if b-a >= 17:
                t, r = radians((a+b)/2),(level-.5)/3
                text = node["name"] if len(node["name"])<=8 else node["name"][:6]+"…"
                ax.text(r*cos(t),r*sin(t),text,ha="center",va="center",fontsize=7,
                        color="white" if level<3 else "#0d162f")
            cursor = a
            for child in node["children"]:
                if child["value"] <= 0:
                    continue
                end = cursor+(b-a)*child["value"]/node["value"]
                draw_radial(child,cursor,end,level+1,color)
                cursor = end
        cursor = 90
        for i, parent in enumerate(root["children"]):
            if parent["value"] <= 0:
                continue
            end = cursor+360*parent["value"]/total
            draw_radial(parent,cursor,end,1,colors[i % len(colors)])
            cursor = end
        ax.set_xlim(-1.05,1.05)
        ax.set_ylim(-1.05,1.05)
        ax.set_aspect("equal")
    else:
        x = 0
        for i, parent in enumerate(root["children"]):
            if parent["value"] <= 0:
                continue
            width = parent["value"]/total
            y = 0
            color = colors[i % len(colors)]
            for child in parent["children"]:
                if child["value"] <= 0:
                    continue
                height = child["value"]/parent["value"]
                tile = Rectangle((x,y),width,height,edgecolor="white",linewidth=1.5,facecolor=color,alpha=.84)
                ax.add_patch(tile)
                if width >= .13 and height >= .13:
                    text = child["name"] if len(child["name"])<=9 else child["name"][:7]+"…"
                    label = ax.text(x+width/2,y+height/2,f"{text} {format_value(child['value'])}",
                                    ha="center",va="center",color="white",fontsize=8,clip_on=True)
                    label.set_clip_path(tile)
                y += height
            if width >= .1:
                ax.text(x+width/2,1.033,parent["name"]+" "+format_value(parent["value"]),
                        ha="center",va="center",fontsize=8,clip_on=True)
            x += width
        ax.set_xlim(0,1)
        ax.set_ylim(0,1.07)
    ax.axis("off")
    caption = str(cfg.get("title") or "层级构成")
    if model["partial"]:
        caption += "（已返回部分）"
    ax.set_title(caption,fontsize=11)
    path = _out(out_dir,name)
    fig.tight_layout()
    fig.savefig(path,bbox_inches="tight")
    plt.close(fig)
    return str(path)


def _sequence_chart(data, cfg, out_dir, name, primary):
    from terminator.render.sequence_charts import funnel, waterfall, format_value

    plt = _pyplot()
    color = _series_palette(primary, [])[0]
    if cfg["chart_type"] == "funnel":
        valid, incomplete, rows = funnel(data, cfg)
        if not valid or not rows:
            return ""
        fig, ax = plt.subplots(figsize=(6.8, max(2.4,.32*len(rows)+.8)), dpi=220)
        count = [row[2] for row in rows]
        pos = list(range(len(rows)))
        ax.barh(pos, count, left=[-n/2 for n in count], height=.6, color=color)
        ax.set_yticks(pos, [row[0] for row in rows], fontsize=8)
        ax.invert_yaxis()
        m = max(count) or 1
        for i, n in enumerate(count):
            ax.text(n/2 + m*.025, i, format_value(n), va="center", fontsize=8)
        ax.set_xlim(-m*.55,m*.70)
        ax.xaxis.set_visible(False)
        ax.spines[["left","right","top","bottom"]].set_visible(False)
        if incomplete:
            ax.text(0.5,-.11,"观察窗口不足或来源截断", transform=ax.transAxes, ha="center",fontsize=8)
    else:
        steps, problem, partial, diff = waterfall(data,cfg)
        if problem or not steps:
            return ""
        fig, ax = plt.subplots(figsize=(6.8,3.4),dpi=220)
        for i, (_, delta, before, after, boundary) in enumerate(steps):
            ax.bar(i,abs(after-before),bottom=min(before,after),width=.64,
                   color=color if boundary else "#286858" if delta>=0 else "#9a4040")
            label = ("+" if delta>0 and not boundary else "")+format_value(delta)
            ax.annotate(label,(i,max(before,after)),xytext=(0,3), textcoords="offset points",ha="center",fontsize=8)
            if i < len(steps)-1:
                next_row = steps[i+1]
                link = next_row[3] if next_row[4] else next_row[2]
                if abs(link-after)<1e-8:
                    ax.plot([i+.32,i+1-.32],[after,after],linestyle="--",linewidth=.7,color="#626879")
        ax.axhline(0,linewidth=.7,color="#626879")
        ax.set_xticks(list(range(len(steps))),[s[0] for s in steps],rotation=30,ha="right",fontsize=8)
        _plain_ticks(ax)
        if partial or abs(diff or 0)>1e-8:
            ax.set_xlabel("来源不完整" if partial else f"总额不闭合，差 {format_value(diff)}",fontsize=8)
    ax.set_title(str(cfg.get("title") or "有序过程"),fontsize=10)
    path = _out(out_dir,name)
    fig.tight_layout()
    fig.savefig(path,bbox_inches="tight")
    plt.close(fig)
    return str(path)


def _paired_chart(data, cfg, out_dir, name, primary):
    from terminator.render.paired_points import collect_pairs, diameter, format_value

    points, _, _, sized, scale, clipped = collect_pairs(data, cfg)
    if not points:
        return ""
    colors = _series_palette(cfg.get("color") or primary or "#3b32f9", _GROUP_COLORS)
    plt = _pyplot()
    fig, ax = plt.subplots(figsize=(6.8, 3.9), dpi=220)
    groups = sorted({p[3] for p in points})
    for i, group in enumerate(groups):
        color = colors[i % len(colors)]
        batch = [p for p in points if p[3] == group]
        for tag, marker, hollow in (("positive", "o", False), ("zero", "o", True),
                                     ("missing", "D", True), ("negative", "D", False)):
            def kind(p):
                n = p[4]
                return "positive" if not sized or (n is not None and n > 0) else (
                    "missing" if n is None else "zero" if n == 0 else "negative")
            subset = [p for p in batch if kind(p) == tag]
            if not subset:
                continue
            ax.scatter([p[0] for p in subset], [p[1] for p in subset],
                       s=[(diameter(p[4], scale) if sized else 8) ** 2 * .55 for p in subset],
                       marker=marker, edgecolors=color, facecolors="none" if hollow else color, alpha=.72,
                       linewidths=.6, label=group if tag == kind(batch[0]) else "_nolegend_")
    ax.set_xlabel(str(cfg["scatter_x"]))
    ax.set_ylabel(str(cfg["scatter_y"]))
    title = str(cfg.get("title") or "逐行散点")
    if sized and scale > 0:
        title += "\n气泡面积上限 " + format_value(scale) + str(cfg.get("scatter_unit") or "")
        if clipped:
            title += f"，截顶 {clipped} 处"
    ax.set_title(title, fontsize=10)
    handles, labels = ax.get_legend_handles_labels()
    if len(groups) < 2:
        handles, labels = [], []
    if sized and scale > 0:
        unit = str(cfg.get("scatter_unit") or "")
        for n in (scale / 9, 4 * scale / 9, scale):
            handles.append(ax.scatter([], [], s=diameter(n, scale) ** 2 * .55, color=colors[0], alpha=.72))
            labels.append(format_value(n) + unit)
    if handles:
        ax.legend(handles, labels, loc="center left", bbox_to_anchor=(1.02, .5), frameon=False, fontsize=8)
    _plain_ticks(ax)
    ax.grid(alpha=.17)
    path = _out(out_dir, name)
    fig.tight_layout()
    fig.savefig(path, bbox_inches="tight")
    plt.close(fig)
    return str(path)


def _share_chart(data, cfg, out_dir, name, primary, width_cm=None):
    from terminator.render.share_charts import chart_data, donut_shares, stack_shares
    from terminator.render.kpi_card import format_value

    rows, opts, limit = chart_data(data, cfg)
    label, value = cfg.get("label", "key"), cfg.get("value", "count")
    if isinstance(value, list):
        if len(value) != 1:
            return ""
        value = str(value[0])
    color = cfg.get("color") or opts.get("color") or primary
    colors = _series_palette(color or "#3b32f9", _GROUP_COLORS)
    plt = _pyplot()
    if cfg["chart_type"] == "stack_pct":
        groups, items, partial = stack_shares(data, rows, label, cfg.get("group", ""), value, limit)
        if not items or not any(not item[3] for item in items):
            return ""
        fig, ax = plt.subplots(figsize=(6.9, 3.4), dpi=220)
        pos = list(range(len(items)))
        bottoms = [0.0] * len(items)
        for i, group in enumerate(groups):
            values = [100 * cells.get(group, 0) / total if not problem else 0
                      for _, cells, total, problem in items]
            ax.bar(pos, values, bottom=bottoms, width=.62, label=group, color=colors[i % len(colors)])
            bottoms = [a + b for a, b in zip(bottoms, values)]
        ax.set_xticks(pos, [label for label, *_ in items], rotation=30, ha="right", fontsize=8)
        ax.set_ylim(0, 100)
        ax.set_yticks([0, 25, 50, 75, 100], ["0%", "25%", "50%", "75%", "100%"])
        for i, (_, _, _, problem) in enumerate(items):
            if problem:
                ax.text(i, 2, "无基数" if problem == "无基数" else "不适用", fontsize=8, ha="center")
        if partial:
            ax.set_xlabel("仅已返回分项（可能截断）", fontsize=8)
        ax.legend(loc="center left", bbox_to_anchor=(1.02, .5), frameon=False, fontsize=8)
    else:
        shares = value == "share_pct" or opts.get("donut_basis") == "percent"
        result = donut_shares(data, rows, label, value, limit, shares, opts.get("donut_complete") is True, opts.get("donut_total") or "")
        if result["problem"]:
            return ""
        compact = width_cm is not None and width_cm < 12
        size = (max(width_cm/2.54, 2.3), 2.15) if compact else (5.2, 3.6)
        fig, ax = plt.subplots(figsize=size, dpi=260)
        items, center = result["items"], result["center"]
        wedges, _ = ax.pie([p[2] for p in items], startangle=90, counterclock=False,
            colors=["#868a97" if part[3] else colors[i % len(colors)] for i, part in enumerate(items)],
            wedgeprops={"width": .35, "edgecolor": "white", "linewidth": .5})
        text = "全量未知" if center is None else f"总量\n{format_value(center)}{opts.get('unit') or cfg.get('unit') or ''}"
        ax.text(0, 0, text, va="center", ha="center", fontsize=10)
        keys = [f"{k} {format_value(n)} · {format_value(share)}%" if not shares else f"{k} {format_value(share)}%"
                for k, n, share, _ in items]
        ax.legend(wedges, keys, loc="upper center" if compact else "center left",
                  bbox_to_anchor=(.5, -.02) if compact else (1.02, .5), frameon=False,
                  fontsize=8.5 if compact else 10, handlelength=1, borderaxespad=0)
    path = _out(out_dir, name)
    fig.tight_layout()
    fig.savefig(path, bbox_inches="tight")
    plt.close(fig)
    return str(path)


def bar(
    labels: Sequence[str],
    series: dict[str, Sequence[float]],
    title: str,
    out_dir: Path,
    name: str = "bar",
    horizontal: bool = True,
    xlabel: str = "数量",
    show_values: bool = False,
    log: bool = False,
    pct: bool = False,
    unit: str = "",
    pct_digits: int = 1,
    primary: str = "",
    grouped: bool = False,
    width_cm: float | None = None,
    category_label: str = "",
    point_marks: Sequence[tuple[str, int]] = (),
) -> str:
    plt = _pyplot()
    count = len(series) or 1
    size = (7.2, max(3.0, 0.32 * len(labels) + 1.2))
    if width_cm and width_cm < 14:
        size = (max(2.7, width_cm / 2.54), max(2.3, size[1] * .73))
    fig, ax = plt.subplots(figsize=size, dpi=300)
    colors = _series_palette(primary, _GROUP_COLORS if grouped else ["#94a3b8", "#f59e0b"])
    positions = list(range(len(labels)))
    offsets = [i / count - (count - 1) / (2 * count) for i in range(count)]
    flat = [float(value) for values in series.values() for value in values if isfinite(value)]
    use_log = log and bool(flat) and min(flat) > 0
    number = (lambda value: f"{value:.{pct_digits}f}") if pct else _number_format(flat)
    suffix = unit or ("%" if pct else "")
    def fmt(value: float) -> str:
        return number(value) + suffix

    for idx, (label, values) in enumerate(series.items()):
        pos = [p + offsets[idx] * 0.8 for p in positions]
        if horizontal:
            rects = ax.barh(pos, list(values), height=0.8 / count, label=label, color=colors[idx % len(colors)])
        else:
            rects = ax.bar(pos, list(values), width=0.8 / count, label=label, color=colors[idx % len(colors)])
        if show_values:
            for rect, value in zip(rects, values):
                if not isfinite(value):
                    continue
                if horizontal:
                    ax.text(rect.get_width(), rect.get_y() + rect.get_height() / 2, fmt(float(value)), va="center", ha="left", fontsize=6.5, color="#1f2937")
                else:
                    ax.text(rect.get_x() + rect.get_width() / 2, rect.get_height(), fmt(float(value)), ha="center", va="bottom", fontsize=6.5, color="#1f2937")
    if count == 1:
        lookup = {label: i for i, label in enumerate(labels)}
        values = next(iter(series.values()))
        for key, number in point_marks:
            if key not in lookup or not isfinite(values[lookup[key]]):
                continue
            index = lookup[key]
            value = values[index]
            _chart_mark(ax, value if horizontal else index, index if horizontal else value, number)
    if use_log:
        if horizontal:
            ax.set_xscale("log")
        else:
            ax.set_yscale("log")
    elif show_values and flat and min(flat) >= 0 and max(flat) > 0:
        if horizontal:
            ax.set_xlim(0, max(flat) * 1.18)
        else:
            ax.set_ylim(0, max(flat) * 1.16)
    from textwrap import fill

    visible = [fill(str(label), width=12 if width_cm else 22) for label in labels]
    if horizontal:
        ax.set_yticks(positions)
        ax.set_yticklabels(visible, fontsize=8)
        ax.invert_yaxis()
        ax.set_xlabel("" if not title and xlabel == "数量" else xlabel, fontsize=9)
    else:
        ax.set_xticks(positions)
        rotate = len(labels) > 5 or max(map(lambda label: len(str(label)), labels), default=0) > 4
        ax.set_xticklabels(visible, rotation=65 if len(labels)>8 else 36 if rotate else 0,
                           ha="right" if rotate else "center", fontsize=8)
        ax.set_ylabel("" if not title and xlabel == "数量" else xlabel, fontsize=9)
    if category_label:
        if horizontal:
            ax.set_ylabel(category_label, fontsize=9)
        else:
            ax.set_xlabel(category_label, fontsize=9)
    ax.set_title(title, fontsize=11)
    if count > 1:
        ax.legend(fontsize=8, frameon=False)
    _plain_ticks(ax, axis="x" if horizontal else "y")
    ax.grid(axis="x" if horizontal else "y", linestyle=":", linewidth=0.6, color="#cbd5e1")
    path = _out(out_dir, name)
    fig.tight_layout()
    fig.savefig(path, bbox_inches="tight")
    plt.close(fig)
    return str(path)

def area(
    labels: Sequence[str],
    series: dict[str, Sequence[float]],
    title: str,
    out_dir: Path,
    name: str = "area",
    stacked: bool = True,
    ylabel: str = "数量",
    primary: str = "",
    width_cm: float | None = None,
) -> str:
    plt = _pyplot()
    size = (7.4, 3.6)
    if width_cm and width_cm < 14:
        size = (max(2.7, width_cm / 2.54), max(2.3, size[1] * .73))
    fig, ax = plt.subplots(figsize=size, dpi=300)
    palette = _series_palette(primary, ["#f59e0b", "#10b981", "#ef4444", "#8b5cf6", "#14b8a6", "#94a3b8", "#64748b"])
    positions = list(range(len(labels)))
    keys = list(series.keys())
    values = [list(series[key]) for key in keys]
    if len(positions) == 1:
        bottoms = [0.0]
        for idx, key in enumerate(keys):
            value = float(values[idx][0]) if values[idx] else 0.0
            ax.bar([0], [value], bottom=bottoms, width=0.5, label=key, color=palette[idx % len(palette)])
            bottoms = [bottoms[0] + value]
    elif stacked:
        ax.stackplot(positions, *values, labels=keys, colors=palette[: len(keys)], alpha=0.9)
    else:
        for idx, key in enumerate(keys):
            ax.fill_between(positions, list(series[key]), alpha=0.35, color=palette[idx % len(palette)], label=key)
            ax.plot(positions, list(series[key]), linewidth=1.2, color=palette[idx % len(palette)])
    ax.set_xticks(positions)
    step = max(1, (len(labels) + (5 if width_cm else 11)) // (6 if width_cm else 12))
    ax.set_xticklabels([labels[i] if i % step == 0 else "" for i in positions], rotation=30, ha="right", fontsize=8)
    ax.set_ylabel("" if not title and ylabel == "数量" else ylabel, fontsize=9)
    ax.set_title(title, fontsize=11)
    if len(keys) > 1:
        ax.legend(fontsize=8, frameon=False, ncol=min(len(keys), 2), loc="upper center", bbox_to_anchor=(0.5, -0.24))
    _plain_ticks(ax)
    ax.grid(axis="y", linestyle=":", linewidth=0.6, color="#cbd5e1")
    path = _out(out_dir, name)
    fig.tight_layout()
    fig.savefig(path, bbox_inches="tight")
    plt.close(fig)
    return str(path)

def heat(
    rows: Sequence[str],
    cols: Sequence[str],
    matrix: Sequence[Sequence[float]],
    title: str,
    out_dir: Path,
    name: str = "heat",
    xlabel: str = "",
    ylabel: str = "",
    *,
    bounds: tuple[float, float] | None = None,
    unit: str = "",
    physical=None,
) -> str:
    plt = _pyplot()
    width = max(5.6, min(0.42 * len(cols) + 2.6, 12.0))
    height = max(3.0, min(0.34 * len(rows) + 1.4, 9.0))
    if physical:
        width, height = physical[0] / 2.54, physical[1] / 2.54
    fig, ax = plt.subplots(figsize=(width, height), dpi=300)
    data = [list(row) for row in matrix]
    if bounds is None:
        image = ax.imshow(data, aspect="auto", cmap="Blues")
    else:
        import numpy as np

        cmap = plt.get_cmap("Blues").with_extremes(bad="#f1f5f9")
        image = ax.imshow(np.ma.masked_invalid(np.asarray(data, dtype=float)), aspect="auto", cmap=cmap,
                          vmin=bounds[0], vmax=bounds[1])
    ax.set_xticks(list(range(len(cols))))
    if physical:
        from terminator.render.matrix_chart import wrapped

        col_labels = ["\n".join(wrapped(col, physical[3])[0]) for col in cols]
        row_labels = ["\n".join(wrapped(row, physical[2])[0]) for row in rows]
    else:
        col_labels = [_short_label(col) for col in cols]
        row_labels = [_short_label(row) for row in rows]
    ax.set_xticklabels(col_labels, rotation=0 if physical else 30, ha="center" if physical else "right",
                       fontsize=8 if physical else 6.5 if len(cols) > 10 else 7)
    ax.set_yticks(list(range(len(rows))))
    ax.set_yticklabels(row_labels, fontsize=8 if physical else 6.5 if len(rows) > 12 else 7)
    if xlabel:
        ax.set_xlabel("" if not title and xlabel == "数量" else xlabel, fontsize=9)
    if ylabel:
        ax.set_ylabel("" if not title and ylabel == "数量" else ylabel, fontsize=9)
    ax.set_title(title, fontsize=11)
    color_cutoff = (bounds[0] + (bounds[1] - bounds[0]) * .55 if bounds else
                    (max((max(row) for row in data if row), default=0) or 1) * .55)
    for r, row in enumerate(data):
        for c, value in enumerate(row):
            if (bounds is not None and value is not None) or (bounds is None and value):
                text = _line_value_label(value, "%" if unit == "%" else "") if bounds else "%d" % value
                ax.text(c, r, text, ha="center", va="center", fontsize=8 if physical else 6,
                        color="white" if value > color_cutoff else "#1f2937")
    bar_handle = fig.colorbar(image, ax=ax, fraction=0.025, pad=0.02)
    if unit:
        bar_handle.set_label(unit, fontsize=8 if physical else 7)
    bar_handle.ax.tick_params(labelsize=8 if physical else 7)
    path = _out(out_dir, name)
    fig.tight_layout()
    fig.savefig(path, bbox_inches=None if physical else "tight")
    plt.close(fig)
    return str(path)

def safe(fn, *args: Any, **kwargs: Any) -> str:
    try:
        return fn(*args, **kwargs)
    except Exception as exc:
        logger.warning("docx 图表生成失败（%s）: %s" % (getattr(fn, "__name__", fn), exc))
        return ""


def _series_from_rows(rows: Sequence[Any], label_key: str, value_key: str, group_key: str) -> dict[str, list[float]]:
    if not group_key:
        return {"数量": [float((row.get(value_key) if isinstance(row, dict) else 0) or 0) for row in rows]}
    flat = [row for row in rows if isinstance(row, dict) and group_key in row and not isinstance(row.get(group_key), (list, tuple))]
    if flat:
        ordered: list[str] = []
        grouped: dict[str, dict[str, float]] = {}
        for row in flat:
            label = str(row.get(label_key) or "")
            if label not in ordered:
                ordered.append(label)
            try:
                value = float(row.get(value_key) or 0)
            except (TypeError, ValueError):
                value = 0.0
            grouped.setdefault(str(row.get(group_key) or ""), {})[label] = value
        return {group: [mapping.get(label, 0.0) for label in ordered] for group, mapping in grouped.items()}
    grouped: dict[str, dict[str, float]] = {}
    for row in rows:
        if not isinstance(row, dict):
            continue
        label = str(row.get(label_key) or "")
        cell = row.get(group_key)
        if isinstance(cell, (list, tuple)):
            for item in cell:
                if not isinstance(item, dict):
                    continue
                try:
                    grouped.setdefault(str(item.get("key") or ""), {})[label] = float(item.get("count") or 0)
                except (TypeError, ValueError):
                    continue
            continue
        group = str(cell or "")
        try:
            value = float(row.get(value_key) or 0)
        except (TypeError, ValueError):
            value = 0.0
        grouped.setdefault(group, {})[label] = value
    labels = [str((row.get(label_key) if isinstance(row, dict) else "") or "") for row in rows]
    ordered = []
    for label in labels:
        if label not in ordered:
            ordered.append(label)
    return {group: [mapping.get(label, 0.0) for label in ordered] for group, mapping in grouped.items()}


def _matrix_from_rows(rows: Sequence[Any], row_key: str, col_key: str, transpose: bool = False, value_key: str = "count") -> tuple[list[str], list[str], list[list[float]]]:
    if not row_key or not col_key:
        return [], [], []
    table: dict[str, dict[str, float]] = {}
    col_totals: dict[str, float] = {}
    for row in rows:
        if not isinstance(row, dict):
            continue
        r = str(row.get(row_key) or "")
        cell = row.get(col_key)
        if isinstance(cell, (list, tuple)):
            pairs = [(str(item.get("key") or ""), float(item.get("count") or 0)) for item in cell if isinstance(item, dict)]
        else:
            try:
                pairs = [(str(cell or ""), float(row.get(value_key) or 0))]
            except (TypeError, ValueError):
                pairs = [(str(cell or ""), 0.0)]
        for c, value in pairs:
            if not c:
                continue
            head, tail = (c, r) if transpose else (r, c)
            table.setdefault(head, {})[tail] = table.setdefault(head, {}).get(tail, 0.0) + value
            col_totals[tail] = col_totals.get(tail, 0.0) + value
    heat_rows = sorted(table.keys(), key=lambda key: -sum(table[key].values()))
    heat_cols = sorted(col_totals.keys(), key=lambda key: -col_totals[key])
    matrix = [[table[r].get(c, 0.0) for c in heat_cols] for r in heat_rows]
    return heat_rows, heat_cols, matrix


def render_metric_chart(
    text: str, raw: dict, out_dir: Path, primary_color: str = "", chart_defaults: dict | None = None,
    width_cm: float | None = None,
) -> tuple[str, str]:
    parts = [part.strip() for part in text.replace("[图表]", "", 1).split("|")]
    if len(parts) < 5:
        return "", ""
    metric_id, rows_key, label_key, value_key, chart_type = parts[:5]
    value_keys = [k.strip() for k in value_key.split(",") if k.strip()] or [value_key]
    title = parts[5] if len(parts) > 5 else ""
    limit = int(parts[6]) if len(parts) > 6 and parts[6].isdigit() else 0
    defaults = (chart_defaults or {}).get(chart_type, {})
    options = {str(k): str(v) for k, v in defaults.items()} if isinstance(defaults, dict) else {}
    options.pop("point_decoration", None)
    for part in parts[7:]:
        if "=" in part:
            key, _, value = part.partition("=")
            options[key.strip()] = value.strip()
    positional = [part for part in parts[7:] if "=" not in part]

    from terminator.render.chart_marks import decode, points

    axes, marks = decode(options.get("point_decoration")) if chart_type in ("line", "bar", "barh") else ({}, [])
    block_color = options.get("color", "")
    primary = block_color if _is_hex_color(block_color) else primary_color

    def _flag(name: str) -> bool:
        return options.get(name, "").lower() in ("1", "true", "yes")

    def _float(name: str, default: float) -> float:
        try:
            return float(options.get(name) or default)
        except (TypeError, ValueError):
            return default

    from terminator.render.renderers_core import _find_metric_data
    from terminator.render.table_section import _value

    data = _find_metric_data(raw, metric_id)
    plot_title = "" if _flag("captioned") or width_cm else title
    if chart_type == "matrix_heat":
        import json
        from urllib.parse import unquote

        from terminator.render.matrix_chart import view

        try:
            document = json.loads(unquote(options.get("matrix_chart", "")))
            cfg = document["config"]
            matrix = view(data, cfg)
            rs, re, cs, ce = document["panel"]
            if not (0 <= rs < re <= len(matrix.rows) and 0 <= cs < ce <= len(matrix.cols)):
                return "", title
            caption = str(cfg.get("title") or title)
            panel = f"分片 {document['part']}/{document['count']}" if document["count"] > 1 else ""
            physical = document.get("physical")
        except (ValueError, TypeError, KeyError, AttributeError):
            return "", title
        name = f"matrix_{len(list(out_dir.glob('*.png')))}"
        path = safe(heat, matrix.rows[rs:re], matrix.cols[cs:ce], [r[cs:ce] for r in matrix.values[rs:re]],
                    "" if physical else panel or ("" if _flag("captioned") else caption), out_dir, name,
                    matrix.col_label, matrix.row_label, bounds=matrix.bounds, unit=matrix.unit, physical=physical)
        return path, caption
    if chart_type == "bullet_chart":
        import json
        from urllib.parse import unquote

        try:
            cfg=json.loads(unquote(options.get("bullet_chart","")))
        except (TypeError,ValueError):
            return "", ""
        if not isinstance(cfg,dict) or cfg.get("chart_type")!="bullet":
            return "", ""
        name=f"bullet_{len(list(out_dir.glob('*.png')))}"
        return safe(_bullet_chart,data,cfg,out_dir,name,primary),title
    if chart_type == "state_grid":
        import json
        from urllib.parse import unquote

        try:
            cfg=json.loads(unquote(options.get("state_grid","")))
        except (TypeError,ValueError):
            return "", ""
        if not isinstance(cfg,dict) or cfg.get("chart_type") not in ("calendar","cohort"):
            return "", ""
        name=f"state_grid_{len(list(out_dir.glob('*.png')))}"
        return safe(_state_grid,data,cfg,out_dir,name,primary),title
    if chart_type == "distribution_chart":
        import json
        from urllib.parse import unquote

        try:
            cfg = json.loads(unquote(options.get("distribution_chart", "")))
        except (TypeError, ValueError):
            return "", ""
        if not isinstance(cfg, dict) or cfg.get("chart_type") not in ("histogram", "boxplot"):
            return "", ""
        name = f"distribution_{len(list(out_dir.glob('*.png')))}"
        return safe(_distribution_chart, data, cfg, out_dir, name, primary), title
    if chart_type == "mixed_chart":
        import json
        from urllib.parse import unquote

        try:
            cfg = json.loads(unquote(options.get("mixed_chart", "")))
        except (TypeError, ValueError):
            return "", ""
        if not isinstance(cfg, dict) or cfg.get("chart_type") not in ("combo", "pareto"):
            return "", ""
        name = f"mixed_{len(list(out_dir.glob('*.png')))}"
        return safe(_mixed_chart, data, cfg, out_dir, name, primary), title
    if chart_type == "hierarchy_chart":
        import json
        from urllib.parse import unquote

        try:
            cfg = json.loads(unquote(options.get("hierarchy_chart", "")))
        except (TypeError, ValueError):
            return "", ""
        if not isinstance(cfg, dict) or cfg.get("chart_type") not in ("treemap","sunburst"):
            return "", ""
        name = f"hierarchy_{len(list(out_dir.glob('*.png')))}"
        return safe(_hierarchy_chart, data, cfg, out_dir, name, primary), title
    if chart_type == "sequence_chart":
        import json
        from urllib.parse import unquote

        try:
            cfg = json.loads(unquote(options.get("sequence_chart", "")))
        except (TypeError, ValueError):
            return "", ""
        if not isinstance(cfg, dict) or cfg.get("chart_type") not in ("funnel","waterfall"):
            return "", ""
        name = f"sequence_{len(list(out_dir.glob('*.png')))}"
        return safe(_sequence_chart, data, cfg, out_dir, name, primary), title
    if chart_type == "paired_chart":
        import json
        from urllib.parse import unquote

        try:
            cfg = json.loads(unquote(options.get("paired_chart", "")))
        except (TypeError, ValueError):
            return "", ""
        if not isinstance(cfg, dict) or not cfg.get("scatter_x") or not cfg.get("scatter_y") or cfg["scatter_x"] == cfg["scatter_y"]:
            return "", ""
        name = f"pairs_{len(list(out_dir.glob('*.png')))}"
        return safe(_paired_chart, data, cfg, out_dir, name, primary), title
    if chart_type == "share_chart":
        import json
        from urllib.parse import unquote

        try:
            cfg = json.loads(unquote(options.get("share_chart", "")))
        except (TypeError, ValueError):
            return "", ""
        if not isinstance(cfg, dict) or cfg.get("chart_type") not in ("stack_pct", "donut"):
            return "", ""
        name = f"share_{len(list(out_dir.glob('*.png')))}"
        return safe(_share_chart, data, cfg, out_dir, name, primary, width_cm), str(cfg.get("title") or title)
    if chart_type == "kpi_trend":
        import json
        from urllib.parse import unquote
        from terminator.render.kpi_card import evaluate

        try:
            spec = json.loads(unquote(options.get("kpi", "")))
            cfg = spec["card"]
            card = evaluate(data.get(spec["rows"]), cfg)
        except (TypeError, ValueError, KeyError, AttributeError):
            return "", ""
        points = card.get("points", ())
        if not any(v is not None for _, v in points):
            return "", ""
        name = f"kpi_{len(list(out_dir.glob('*.png')))}"
        return safe(_kpi_spark, points, out_dir, name, primary, cfg.get("mark_latest") is not False), title
    legacy = chart_type in ("stack", "heat", "line_anomaly") or (chart_type == "area" and bool(positional))
    field = options.get("series_field")
    if chart_type == "line":
        from urllib.parse import unquote
        from terminator.render.long_series import line_series_field

        historical = positional[0] if len(positional) == 1 else ""
        field, problem = line_series_field(unquote(field) if field else None, historical)
        if problem or (field and (field in (label_key, value_key) or len(value_keys) != 1)):
            return "", title
    rows = data[rows_key] if rows_key in data else _value(data, rows_key)
    if not rows and (legacy or not (_flag("strict_rows") or (chart_type == "line" and field))):
        rows = data.get("items") or data.get("buckets") or []
    if isinstance(rows, dict):
        rows = [{"key": key, "count": value} for key, value in rows.items()]
    if not isinstance(rows, (list, tuple)):
        return "", ""
    if chart_type == "heat":
        heat_rows, heat_cols, matrix = _matrix_from_rows(
            rows,
            positional[0] if positional else "",
            positional[1] if len(positional) > 1 else "",
            _flag("transpose"),
            value_key,
        )
        if not heat_rows:
            return "", ""
        name = f"heat_{len(list(out_dir.glob('*.png')))}"
        path = safe(heat, heat_rows, heat_cols, matrix, title, out_dir, name, positional[2] if len(positional) > 2 else "", "")
        return path or "", title
    if not legacy:
        rows = [row for row in rows if isinstance(row, dict)]
    order = options.get("value_order") if not legacy else None
    if chart_type in ("line", "bar") and field:
        from urllib.parse import unquote
        from terminator.render.long_series import align

        labels, aligned, problem = align(
            rows, label_key, field if chart_type == "line" else unquote(field), value_key, chart_type == "line",
            limit, order, unquote(options.get("sort_series", "")),
        )
        if problem:
            return "", ""
        series = {g: [float("nan") if n is None else n for n in values] for g, values in aligned.items()}
        name = "%s_%s" % (metric_id, len(list(out_dir.glob("*.png"))))
        unit = options.get("unit", "")
        caption = options.get("ylabel") or unit or value_key
        if chart_type == "line" and options.get("line_layout") == "facet":
            from terminator.render.chart_marks import facet_anchors

            path = safe(_facet_line, labels, series, out_dir, name, caption,
                        options.get("facet_scale", "shared"), options.get("facet_marks", ""),
                        primary or "#3b32f9", unit or ("%" if value_key == "share_pct" or _flag("pct") else ""), width_cm,
                        facet_anchors(options.get("facet_decoration")))
        elif chart_type == "line":
            path = safe(line, labels, series, plot_title, out_dir, name, caption, width_cm=width_cm,
                        primary=primary or "#3b32f9", grouped=True, show_values=_flag("values"),
                        unit=unit or ("%" if value_key == "share_pct" or _flag("pct") else ""))
        else:
            path = safe(bar, labels, series, plot_title, out_dir, name, _flag("vertical"),
                        options.get("xlabel") or caption, _flag("values"), width_cm=width_cm, unit=unit, primary=primary or "#3b32f9", grouped=True)
        return path, title
    ordered = order in ("asc", "desc")
    decoration_rows = rows
    if limit and not ordered:
        rows = rows[:limit]
    numerator = options.get("numerator") or ""
    share_pct = not legacy and value_key == "share_pct" and not numerator
    pct = _flag("pct") or bool(numerator) or share_pct
    unit = axes.get("unit") or options.get("unit", "")
    totals_by_key: dict[str, dict[str, float]] = {key: {} for key in value_keys}
    label_order: list[str] = []
    for row in rows:
        if legacy:
            label = str((row.get(label_key) if isinstance(row, dict) else row) or "")
            if label == "":
                continue
            if label not in label_order:
                label_order.append(label)
            for key in value_keys:
                cell = (row.get(numerator or key) if isinstance(row, dict) else 0) or 0
                try:
                    value = float(cell)
                except (TypeError, ValueError, OverflowError):
                    value = 0.0
                totals_by_key[key][label] = totals_by_key[key].get(label, 0.0) + value
            continue
        label = row[label_key] if label_key in row else _value(row, label_key)
        if isinstance(label, bool) or not isinstance(label, (str, int, float)) or not str(label).strip():
            continue
        cells: list[float] = []
        broken = False
        for key in value_keys:
            field = numerator or key
            cell = row[field] if field in row else _value(row, field)
            if isinstance(cell, bool):
                broken = True
                break
            try:
                value = float(cell)
            except (TypeError, ValueError, OverflowError):
                broken = True
                break
            if numerator:
                base = row.get("count")
                base = float(base or 0)
                value = value / base * 100 if base else 0.0
            if not isfinite(value):
                broken = True
                break
            cells.append(value)
        if broken:
            continue
        name = str(label)
        if name not in label_order:
            label_order.append(name)
        for key, value in zip(value_keys, cells):
            totals_by_key[key][name] = totals_by_key[key].get(name, 0.0) + value
    labels = label_order
    if ordered:
        first = totals_by_key[value_keys[0]]
        labels = sorted(labels, key=lambda label: first.get(label, 0.0), reverse=order == "desc")
        if limit:
            labels = labels[:limit]
    values = [totals_by_key[value_keys[0]].get(label, 0.0) for label in labels]
    series_values = {key: [totals_by_key[key].get(label, 0.0) for label in labels] for key in value_keys}
    if (axes or marks) and not numerator and len(value_keys) == 1:
        # When decorated, render the same category set used to decide which marks publish.
        plotted = points(decoration_rows, label_key, value_key, limit, order)
        labels, values = list(plotted), list(plotted.values())
        series_values = {value_key: values}
    if not labels or (legacy and not any(values)):
        return "", ""
    value_label = axes.get("value") or options.get("ylabel") or unit or ("占比(%)" if pct else "数量")
    axis_label = axes.get("value") or options.get("xlabel") or value_label
    if axes.get("unit"):
        value_label = value_label if unit in value_label else f"{value_label}（{unit}）"
        axis_label = axis_label if unit in axis_label else f"{axis_label}（{unit}）"
    show_values = pct or _flag("values")
    name = "%s_%s" % (metric_id, len(list(out_dir.glob("*.png"))))
    if chart_type == "line":
        line_series = {key: series_values[key] for key in value_keys}
        path = safe(line, labels, line_series, plot_title, out_dir, name, value_label, primary=primary,
                    width_cm=width_cm, show_values=_flag("values"), unit=unit or ("%" if pct else ""),
                    category_label=axes.get("category", ""), point_marks=marks)
    elif chart_type == "line_anomaly":
        points = []
        lookup = dict(zip(labels, values))
        for row in data.get("anomaly_rows") or data.get("rows") or []:
            if not isinstance(row, dict) or not row.get("kind"):
                continue
            month = str(row.get("month") or row.get("key") or "")
            level = float(lookup.get(month) or row.get("count") or 0)
            points.append((month, level, "%s %s" % (row.get("kind"), row.get("amplitude") or "")))
        path = safe(line, labels, {value_label: values}, title, out_dir, name, value_label, (), points, primary=primary)
    elif chart_type == "pie":
        path = safe(
            pie,
            labels,
            values,
            title,
            out_dir,
            name,
            _float("min_share", 0.0),
            _flag("legend"),
            _float("label_min_share", 0.02),
            unit or ("%" if pct else "条"),
            pct,
            share_pct,
            preserve_order=ordered,
            primary=primary,
        )
    elif chart_type in ("area", "stack"):
        series = _series_from_rows(rows, label_key, value_key, positional[0] if positional else "") if legacy else {value_label: values}
        path = safe(area, labels, series, plot_title, out_dir, name, chart_type == "stack", value_label, primary=primary, width_cm=width_cm)
    else:
        bar_series = (
            {key: series_values[key] for key in value_keys}
            if len(value_keys) > 1
            else {axis_label: values}
        )
        path = safe(
            bar,
            labels,
            bar_series,
            plot_title,
            out_dir,
            name,
            chart_type == "barh" or _flag("vertical"),
            axis_label,
            show_values,
            _flag("log"),
            pct,
            unit,
            2 if share_pct else 1,
            primary=primary,
            width_cm=width_cm,
            category_label=axes.get("category", ""),
            point_marks=marks,
        )
    return path or "", title


def chart_for_placeholder(
    text: str, raw: dict, out_dir: Path, primary_color: str = "", chart_defaults: dict | None = None,
    width_cm: float | None = None,
) -> tuple[str, str]:
    if "|" not in text:
        return "", ""
    path, title = render_metric_chart(text, raw, out_dir, primary_color, chart_defaults, width_cm)
    if path or "strict_rows=1" in text.split("|")[7:]:
        return path, title
    return "", ""

