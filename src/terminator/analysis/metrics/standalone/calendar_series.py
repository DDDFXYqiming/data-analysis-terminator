"""Calendar series and compatible analyses over one exact portable aggregation."""
from __future__ import annotations

from collections import defaultdict
from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal, localcontext

from terminator.analysis.portable import AnalysisSpec, Dimension, Measure, Period
from terminator.analysis.portable.definition import instant, offset_minutes
from terminator.analysis.metrics.standalone.contributions import decimal, docs, numeric, ratio

MAX_PERIODS = 2_000
MAX_POINTS = 30_000
DAY = timedelta(days=1)
MODES = {
    "calendar_series": "连续周期",
    "calendar_comparison": "周期环比同比",
    "calendar_accumulation": "逐期累计",
    "calendar_rolling": "滑动窗口",
}
GROUP_KEY = "series_group"


def enum(desc, default, *options):
    return dict(docs("enum", desc), default=default, options=list(options or (default,)))


def day(value, label):
    try:
        out = date.fromisoformat(value)
        if out.isoformat() != value or not 1900 <= out.year <= 9998:
            raise ValueError
        return out
    except (ValueError, TypeError) as exc:
        raise ValueError(f"{label}须填写 YYYY-MM-DD（1900–9998）") from exc


def start_of(d, grain):
    if grain == "week":
        return d - DAY * d.weekday()
    if grain == "month":
        return d.replace(day=1)
    return d


def following(d, grain, change=1):
    if grain == "month":
        y, m = divmod(d.year * 12 + d.month - 1 + change, 12)
        return date(y, m + 1, 1)
    return d + DAY * (7 if grain == "week" else 1) * change


def previous_year(d, grain):
    try:
        if grain == "week":
            iso = d.isocalendar()
            return date.fromisocalendar(iso.year - 1, iso.week, 1)
        return d.replace(year=d.year - 1)
    except ValueError:
        return None  # Feb 29 and ISO week 53 never switch to another period.


def key_of(d, grain):
    return d.isoformat()[:7] if grain == "month" else d.isoformat()


def observed(value, zone):
    if value:
        # Native ISO offset semantics; local boundaries always use the same zone as the query.
        return instant(value, zone) + timedelta(minutes=offset_minutes(zone))
    utc = datetime.now(timezone.utc).replace(tzinfo=None)
    return utc.replace(microsecond=(utc.microsecond // 1000) * 1000) + timedelta(minutes=offset_minutes(zone))


def midnight(d):
    return datetime.combine(d, time.min)


def limits(params, context, zone):
    lo = day(params.get("period_start"), "计算起日")
    end = day(params.get("period_end"), "计算止日")
    if end < lo:
        raise ValueError("计算止日不能早于起日")
    # Even a query clipped by profile boundaries cannot allocate an unlimited output.
    grain = params.get("calendar_interval", "month")
    if grain not in {"day", "week", "month"}:
        raise ValueError("周期粒度必须为日、周或月")
    first = start_of(lo, grain)
    last = start_of(end, grain)
    span = ((last.year-first.year)*12 + last.month-first.month if grain == "month"
            else (last-first).days // (7 if grain == "week" else 1))
    if span >= MAX_PERIODS:
        raise ValueError(f"周期超过 {MAX_PERIODS} 期，请选择更粗的粒度或缩短范围")
    stop = end + DAY
    scope_lo = max(lo, date.fromisoformat(context["start_date"][:10])) if context.get("start_date") else lo
    scope_hi = min(stop, date.fromisoformat(context["end_date"][:10])+DAY) if context.get("end_date") else stop
    profile = context.get("data_profile", {})
    month = str(profile.get("target_month") or "")
    if month:
        compact = month.replace("-", "")
        if len(compact) != 6 or not compact.isdigit():
            raise ValueError("方案目标月份格式无效，无法判断周期覆盖范围")
        m = date(int(compact[:4]), int(compact[4:]), 1)
        scope_lo, scope_hi = max(scope_lo, m), min(scope_hi, following(m, "month"))
    as_of = context.get("_calendar_observed_at") or observed(params.get("calendar_as_of"), zone)
    return lo, stop, max(scope_lo, lo), min(midnight(scope_hi), as_of), grain, scope_hi


class CalendarSeries:
    EXACT_RESULT_VALUES = True
    ANALYSIS_NEEDS_CONTEXT = True
    BLURBS = {
        "calendar_series": "按业务时区补齐周期，分清无记录、无有效值和未完结",
        "calendar_comparison": "在同一组对齐环比和同比；区分缺基期、零基数及未完结",
        "calendar_accumulation": "从计算区间起点连续累计或按年重置，展示范围不改累计值",
        "calendar_rolling": "只使用当前及过去的周期，输出窗口边界、和、均值与覆盖",
    }

    def __init__(self, module):
        self.module = module
        self.DESCRIPTION = self.BLURBS[module]
        schema = {
            "calendar_time_field": dict(docs("string", "周期使用的业务日期或时间", True), fieldType="datetime"),
            "period_start": docs("string", "计算起日（含，YYYY-MM-DD）", True),
            "period_end": docs("string", "计算止日（含，YYYY-MM-DD）", True),
            "calendar_interval": enum("周期粒度（周从周一开始）", "month", "day", "week", "month"),
            "calendar_group_field": dict(docs("string", "可选的独立分组键"), fieldType="not_datetime"),
            "calendar_measure": enum("度量（求和或均值需要数值字段）", "count", "count", "sum", "avg"),
            "calendar_value_field": dict(docs("string", "求和或均值的数值字段"), fieldType="numeric"),
            "calendar_timezone": docs("string", "时区：留空沿用方案，或 UTC / +08:00 等固定偏移"),
            "calendar_as_of": docs("string", "数据观察截至时刻；留空用本次运行时间（不含该时刻）"),
            "calendar_gaps": enum("无记录的整期：留空或对可加度量补零", "gap_auto", "gap_auto", "gap_empty", "gap_zero"),
        }
        if module == "calendar_accumulation":
            schema.update(calendar_reset=enum("累计是否跨年", "reset_none", "reset_none", "reset_year"),
                          shown_start=docs("string", "可选展示起日，按周期开始日期筛选"),
                          shown_end=docs("string", "可选展示止日，按周期开始日期筛选"),
                          reverse_display=dict(docs("boolean", "按日期倒序展示"), default=False))
        if module == "calendar_rolling":
            schema.update(window_periods=dict(docs("integer", "窗口周期数，1–366"), default=3),
                          min_periods=dict(docs("integer", "最少有效期，不能超过窗口"), default=1),
                          include_current=dict(docs("boolean", "窗口包含本期"), default=True))
        self.PARAM_SCHEMA = schema
        self.PARAM_KEYS = tuple(schema)

    def build_analysis(self, definition, context=None):
        if definition.inputs:
            raise ValueError("日历分析需要当前方案记录，不能接入截断的上游表")
        p = definition.params
        profile = (context or {}).get("data_profile", {})
        zone = p.get("calendar_timezone") or profile.get("timezone") or "UTC"
        if context is not None:
            context["_calendar_observed_at"] = observed(p.get("calendar_as_of"), zone)
        _, _, lo, hi, grain, _ = limits(p, context or {}, zone)
        time_field = p.get("calendar_time_field")
        amount = p.get("calendar_value_field")
        operation = p.get("calendar_measure", "count")
        if operation not in {"count", "sum", "avg"} or (operation != "count" and not amount):
            raise ValueError("请选择记录数、或为求和/均值提供数值字段")
        if self.module in {"calendar_accumulation", "calendar_rolling"} and operation == "avg":
            raise ValueError("累计、滑动和只适用于可加度量，不能直接累加周期均值")
        if self.module == "calendar_rolling":
            window_config(p)
        if self.module == "calendar_accumulation":
            display_limits(p)
        if p.get("calendar_gaps", "gap_auto") not in {"gap_auto", "gap_empty", "gap_zero"}:
            raise ValueError("未知的空周期处理方式")
        dims = [Dimension(key="period", field=time_field, grain=grain)]
        if group := p.get("calendar_group_field"):
            dims.append(Dimension(key=GROUP_KEY, field=group))
        columns = [Measure(key="observations", op="count")]
        if operation != "count":
            columns.append(Measure(key="value", op=operation, field=amount))
        if profile.get("field_types", {}).get(time_field) != "datetime":
            # A date-only record has no time; an observed part-day includes its date.
            end = hi.date() + (DAY if hi.time() != time.min else timedelta())
            bound = end.isoformat()
        else:
            bound = hi.isoformat(timespec="milliseconds")  # local to the selected offset
        if hi <= midnight(lo):
            # A bounded empty interval with contradictory predicates, not an unrestricted query.
            from terminator.analysis.portable import Condition
            date_str = lo.isoformat()
            return AnalysisSpec(dimensions=dims, measures=columns, timezone=zone,
                                filters=[Condition(field=time_field, op="gte", value=date_str),
                                         Condition(field=time_field, op="lt", value=date_str)])
        return AnalysisSpec(dimensions=dims, measures=columns,
                            period=Period(field=time_field, start=lo.isoformat(), end=bound), timezone=zone)

    def build_query(self, definition, context):
        return None

    def normalize(self, definition, response, context):
        with localcontext() as ctx:
            ctx.prec = 55
            return build_rows(self.module, definition.params, response, context)


def display_limits(params):
    lo = day(params["shown_start"], "展示起日") if params.get("shown_start") else date.min
    hi = day(params["shown_end"], "展示止日") if params.get("shown_end") else date.max
    if hi < lo or params.get("calendar_reset", "reset_none") not in {"reset_none", "reset_year"}:
        raise ValueError("请检查展示日期顺序与累计重置方式")
    return lo, hi


def window_config(params):
    size = params.get("window_periods", 3)
    minimum = params.get("min_periods", 1)
    if type(size) is not int or type(minimum) is not int or not 1 <= minimum <= size <= 366:
        raise ValueError("窗口必须为 1–366 期，最少有效期须在 1 和窗口大小之间")
    return size, minimum, params.get("include_current", True)


def build_rows(module, p, response, context):
    zone = response.get("timezone") or p.get("calendar_timezone") or context.get("data_profile", {}).get("timezone") or "UTC"
    lo, stop, scope_lo, coverage_hi, grain, scope_hi = limits(p, context, zone)
    scope_label = f"{zone} · {lo} 至 {stop-DAY}（含） · 观察至 {coverage_hi.isoformat(timespec='minutes')}"
    if response.get("complete") is not True or response.get("approximate") is not False:
        return {"rows": [], "calendarSeries": True, "status": "incomplete", "scope": scope_label, "reason": "来源未完整取数，不能补齐空期或继续比较"}
    grouped = "calendar_group_field" in p and bool(p["calendar_group_field"])
    groups = defaultdict(dict)
    if not grouped:
        groups["全部"] = {}
    operation = p.get("calendar_measure", "count")
    blanks = p.get("calendar_gaps", "gap_auto")
    zero = operation != "avg" and (blanks == "gap_zero" or (blanks == "gap_auto" and operation == "count"))
    skipped = 0
    for fact in response.get("items", ()):
        k = fact.get("period")
        if not k:
            skipped += fact.get("observations", 0)
            continue
        g = fact.get(GROUP_KEY) if grouped else "全部"
        if k in groups[g]:
            raise ValueError("源结果重复周期，不能重复加总")
        groups[g][k] = fact
    periods = []
    d = start_of(lo, grain)
    while d < stop:
        periods.append(d)
        d = following(d, grain)
    if len(groups)*len(periods) > MAX_POINTS:
        raise ValueError(f"分组 × 周期超过 {MAX_POINTS} 点，请缩小范围或使用更粗粒度")
    labels = dict(group="分组", period="周期", period_start="周期起点（含）", period_end="周期终点（不含）",
                  value={"count":"记录数", "sum":"数值合计", "avg":"数值均值"}[operation],
                  observations="原始记录数", observed="有原始记录", coverage="覆盖状态", state="数据状态")
    rows = []
    totals, observed_groups = Decimal(0), 0
    for group, facts in sorted(groups.items(), key=lambda e:(e[0] is None, str(e[0]))):
        series = []
        for d in periods:
            k, end = key_of(d, grain), following(d, grain)
            eff_lo, eff_hi = max(midnight(d), midnight(scope_lo)), min(midnight(end), coverage_hi)
            duration = eff_hi-eff_lo if eff_hi > eff_lo else timedelta()
            coverage = ("未覆盖" if end <= scope_lo or d >= scope_hi else
                        "尚未观察" if duration == timedelta() else
                        "完整" if eff_lo == midnight(d) and eff_hi == midnight(end) else "未完结或部分覆盖")
            fact = facts.get(k)
            n = int(fact["observations"]) if fact else 0
            value = (Decimal(n) if operation == "count" else decimal(fact.get("value"))) if fact else (
                Decimal(0) if coverage == "完整" and zero else None)
            if coverage in {"未覆盖", "尚未观察"}:
                value, n = None, 0
            series.append((d, value, duration, dict(group=group,period=k,period_start=d.isoformat(),period_end=end.isoformat(),
                          value=numeric(value),observations=n,observed="是" if n else "否",coverage=coverage,
                          state="有值" if n and value is not None else "无有效值" if n else
                                "无记录，补零" if value is not None else "无记录" if coverage=="完整" else coverage)))
            if value is not None and operation != "avg":
                totals += value
            observed_groups += n
        if module == "calendar_comparison":
            indexed = {item[0]:item for item in series}
            for d,value,duration,row in series:
                prev = following(d, grain, -1)
                for tag,base in (("prev",prev),("year",previous_year(d,grain))):
                    old = indexed.get(base)
                    base_value = old[1] if old else None
                    match = bool(old and (row["coverage"] == old[3]["coverage"] == "完整"
                                          or duration == old[2] and duration.total_seconds() > 0))
                    paired = value is not None and base_value is not None and match
                    row.update({f"{tag}_{suffix}":v for suffix,v in dict(
                        period=key_of(base,grain) if base else None, value=numeric(base_value),
                        delta=numeric(value-base_value) if paired else None,
                        pct=ratio(value-base_value,abs(base_value)) if paired and base_value else None,
                        state="缺基期" if base_value is None else "本期无值" if value is None else
                              "进度不同" if not match else "基期无记录补零" if not base_value and old[3]["observed"] == "否" else
                              "基期为零" if not base_value else
                              "负基期按绝对值作分母" if base_value < 0 else "可比").items()})
        elif module == "calendar_accumulation":
            running, valid, since = Decimal(0), 0, None
            annual = p.get("calendar_reset") == "reset_year"
            for d,value,duration,row in series:
                if since is None or annual and d.year != since.year:
                    since, running, valid = d, Decimal(0), 0
                if value is not None:
                    running,valid = running+value,valid+1
                row.update(cumulative=numeric(running) if valid and duration else None,
                           cumulative_start=max(since, scope_lo, lo).isoformat(),
                           cumulative_policy="每年重置（按周期起点所属年）" if annual else "连续累计")
            shown_lo, shown_hi = display_limits(p)
            series = [item for item in series if shown_lo <= item[0] <= shown_hi]
            if p.get("reverse_display"):
                series.reverse()
        elif module == "calendar_rolling":
            size, minimum, current = window_config(p)
            for i,(_,_,_,row) in enumerate(series):
                boundary = i + int(current)
                window = series[max(0,boundary-size):boundary]
                vals = [v for _,v,_,_ in window if v is not None]
                raw_valid = sum(fr["observed"]=="是" and v is not None for _,v,_,fr in window)
                total = sum(vals,Decimal(0)) if len(vals)>=minimum else None
                row.update(window_start=window[0][3]["period"] if window else None,
                           window_end=window[-1][3]["period"] if window else None, window_slots=len(window),
                           observed_points=raw_valid, valid_points=len(vals), window_sum=numeric(total),
                           window_avg=numeric(total/len(vals)) if total is not None else None,
                           window_state="有效期不足" if total is None else "可算")
        rows.extend(item[3] for item in series)
    if module == "calendar_comparison":
        for tag,label in (("prev","环比"),("year","同比")):
            labels.update({f"{tag}_{key}":label+val for key,val in dict(period="基期",value="基期值",delta="差额",pct="变化率（%）",state="状态").items()})
    elif module == "calendar_accumulation":
        labels.update(cumulative="累计值",cumulative_start="实际累计起点",cumulative_policy="重置方式")
    elif module == "calendar_rolling":
        labels.update(window_start="窗口首期",window_end="窗口末期",window_slots="已有周期数",observed_points="有观测值的周期",
                      valid_points="有效周期（含补零）",window_sum="窗口合计",window_avg="窗口均值",window_state="窗口状态")
    return dict(rows=rows, calendarSeries=True, labels=labels, status="ok" if rows else "empty", scope=scope_label,
                total=numeric(totals) if operation!="avg" else None, observations=observed_groups,
                excluded_missing_time=skipped, timezone=zone,
                reason=None if rows else "当前数据里没有可用于生成周期的分组")
