"""Fail-closed, multidimensional comparison of two complete portable results."""
from __future__ import annotations

import json
import re
from dataclasses import dataclass
from decimal import Decimal
from math import isfinite

_NAME = re.compile(r"[A-Za-z][A-Za-z_0-9]{0,62}")
ROW_COLUMNS = frozenset({
    "before", "after", "before_state", "after_state", "state", "state_label",
    "delta", "growth_pct", "increase_pct", "decrease_pct",
})
ANOMALY_COLUMNS = ("anomaly_state", "anomaly_label")
ANOMALY_PARAMS = ("window_anomaly_pct", "window_anomaly_delta")
ANOMALY_COUNTS = ("anomaly_count", "anomaly_evaluated", "anomaly_not_evaluated", "anomaly_rows_omitted")
COMPARED = ("compared_before_total", "compared_after_total", "compared_delta_total",
            "compared_increase", "compared_decrease")
TOTALS = ("before_total", "after_total", "delta_total", "increase", "decrease")
WINDOW_PARAMS = {
    "window_keys": {"type": "array", "itemType": "string", "desc": "两期都使用的 1–4 个结果分组键"},
    "window_count_key": {"type": "string", "desc": "两期使用同一可加度量的结果列，默认 count"},
    "window_period_field": {"type": "string", "fieldType": "not_datetime", "desc": "用等值账期筛选时指定账期源字段；双日期范围时留空"},
    "window_status_key": {"type": "string", "desc": "可选：上游的报送状态结果列，不用它作为分组身份"},
    "window_reported_value": {"type": "string", "desc": "可选：上游明确已报的值，默认 reported"},
    "window_unopened_value": {"type": "string", "desc": "可选：上游明确未开办的值，默认 not_operating"},
    "window_small_base": {"type": "integer", "desc": "低于此基数不计算增长率，默认 5"},
    "window_anomaly_pct": {"type": "number", "desc": "可选：异常候选的绝对环比下限（%）", "formOmit": "仅已绑定两期的比较可设置"},
    "window_anomaly_delta": {"type": "number", "desc": "可选：异常候选的绝对量变化下限", "formOmit": "仅已绑定两期的比较可设置"},
}
_LABELS = {"missing": "缺期或待核对", "not_operating": "未开办", "reported": "已核对",
           "unkeyed": "分组键缺失", "zero_base": "基数明确为零", "small_base": "基数较小", "ok": "可比较"}


@dataclass(frozen=True)
class WindowSpec:
    keys: tuple[str, ...]
    value: str
    status: str | None
    period: str | None
    reported: str
    unopened: str
    small_base: int
    anomaly: tuple[Decimal, Decimal] | None


def configured(params: dict, inputs: dict) -> bool:
    return bool(WINDOW_PARAMS.keys() & params.keys()
                or isinstance(inputs, dict) and {"before", "after"} & inputs.keys())


def configuration(params: dict, inputs: dict) -> WindowSpec:
    if (not isinstance(inputs, dict) or set(inputs) != {"before", "after"} or not all(isinstance(v, str) and v.strip() for v in inputs.values())
            or inputs["before"] == inputs["after"]):
        raise ValueError("多维比较需绑定两个不同的上游结果（before 和 after）")
    if {"group_field", "before_field", "after_field"} & params.keys():
        raise ValueError("多维窗口比较不同时读取原表字段")
    raw = params.get("window_keys")
    if (not isinstance(raw, list) or not 1 <= len(raw) <= 4
            or any(not isinstance(k, str) or not _NAME.fullmatch(k) or k in ROW_COLUMNS for k in raw)
            or len(set(raw)) != len(raw)):
        raise ValueError("请选择 1–4 个不同且不与结果列重名的上游分组键")
    count, status = params.get("window_count_key", "count"), params.get("window_status_key")
    if (not isinstance(count, str) or not _NAME.fullmatch(count) or count in raw
            or status is not None and (not isinstance(status, str) or not _NAME.fullmatch(status)
                                       or status in {*raw, count})):
        raise ValueError("度量列、报送状态列与分组键必须相互独立")
    if status is None and {"window_reported_value", "window_unopened_value"} & params.keys():
        raise ValueError("使用报送状态值前，请指定报送状态列")
    reported = params.get("window_reported_value", "reported")
    unopened = params.get("window_unopened_value", "not_operating")
    if (any(not isinstance(s, str) or not s.strip() or len(s) > 120 for s in (reported, unopened))
            or reported == unopened):
        raise ValueError("已报与未开办的状态值须为不同的非空文本")
    period = params.get("window_period_field")
    if period is not None and (not isinstance(period, str) or not period or period.strip() != period or len(period) > 255):
        raise ValueError("请输入非空的账期源字段")
    threshold = params.get("window_small_base", 5)
    if type(threshold) is not int or not 1 <= threshold <= 1_000_000:
        raise ValueError("小基数阈值须为 1–1000000 的整数")
    anomaly = None
    if any(key in params for key in ANOMALY_PARAMS):
        from .contributions import decimal

        pct, delta = (decimal(params.get(key)) if type(params.get(key)) in (int, float) else None
                      for key in ANOMALY_PARAMS)
        if pct is None or delta is None or not (0 < pct <= 10**12 and 0 < delta <= 10**12):
            raise ValueError("异常复核须同时填写正的环比百分比下限和绝对量下限（至多 1000000000000）")
        if set(raw) & set(ANOMALY_COLUMNS):
            raise ValueError("异常复核的分组键不能与异常输出列重名")
        anomaly = (pct, delta)
    return WindowSpec(tuple(raw), count, status, period, reported, unopened, threshold, anomaly)


def signature(result: dict, spec: WindowSpec) -> tuple:
    dims = {part["key"]: (part["field"], part.get("grain")) for part in (result.get("dimensions") or [])}
    expected = set(spec.keys) | ({spec.status} if spec.status else set())
    if set(dims) != expected:
        raise ValueError("上下期必须使用相同粒度，只保留配置中的分组键与可选状态列")
    measure = next((m for m in result.get("measures") or [] if m["key"] == spec.value), None)
    if not measure or measure["op"] not in {"count", "sum"}:
        raise ValueError("窗口比较只能使用以相同口径统计的计数或总和")
    where = tuple(sorted(json.dumps(item, sort_keys=True, ensure_ascii=False) for item in measure.get("where") or []))
    return tuple(sorted(dims.items())), measure["op"], measure.get("field"), measure.get("unit", ""), where


def check_bindings(item: dict, definitions: dict) -> None:
    inp = item.get("inputs") or {}
    if not configured(item, inp):
        return
    spec = configuration(item, inp)
    a, b = (definitions.get(inp[slot]) for slot in ("before", "after"))
    if not a or not b or any(v.get("module") != "aggregate" for v in (a, b)):
        raise ValueError("多维窗口上下期须分别绑定完整的通用聚合（aggregate）指标")
    if signature(a, spec) != signature(b, spec):
        raise ValueError("两期分组字段、度量或条件口径不一致")
    if not _common_scope(a, b, spec) or a.get("timezone") != b.get("timezone"):
        raise ValueError("两期除日期/账期以外的筛选范围或时区不一致，不作同口径比较")


def _common_scope(before: dict, after: dict, spec: WindowSpec) -> bool:
    sources = [list(item.get("filters") or []) for item in (before, after)]
    periods = [item.get("period") for item in (before, after)]
    if spec.period:
        if any(p is not None for p in periods):
            raise ValueError("等值账期字段不能与日期范围同时使用")
        phase = []
        for clauses in sources:
            hits = [clause for clause in clauses if clause.get("field") == spec.period]
            if len(hits) != 1 or hits[0].get("op") != "eq" or hits[0].get("value") is None:
                raise ValueError("每期需在同一账期字段上用一个等值条件指定账期")
            clause = hits[0]
            clauses.remove(clause)
            phase.append(clause["value"])
        if phase[0] == phase[1]:
            raise ValueError("上期和本期不得使用同一账期值")
    else:
        from terminator.analysis.portable.definition import instant

        left, right = periods
        if not left or not right or left.get("field") != right.get("field") or not all(
            p.get("start") and p.get("end") for p in periods
        ):
            raise ValueError("请绑定同一日期列上两段明确区间，或指定等值账期源字段")
        bounds = [p[k] for p in periods for k in ("start", "end")]
        explicit_offsets = [bool(re.search(r"(Z|[+-][0-9]{2}:[0-9]{2})$", str(v))) for v in bounds]
        if any(explicit_offsets) and not all(explicit_offsets):
            raise ValueError("两期边界须都用方案时区，或都给出明确偏移，不可混用")
        ls, le, rs, re_ = map(instant, bounds)
        if not ls < le <= rs < re_:
            raise ValueError("上期与本期日期范围须各自有效且不重叠")

    def ordered(filters):
        return sorted(json.dumps(item, sort_keys=True, ensure_ascii=False) for item in filters)

    return ordered(sources[0]) == ordered(sources[1])


def _read(result: dict, spec: WindowSpec) -> dict:
    from .contributions import decimal

    rows = result.get("items")
    if (result.get("complete") is not True or result.get("approximate") is not False
            or result.get("_error") or not isinstance(rows, list)
            or result.get("groups") != len(rows) or not result.get("engine")):
        raise ValueError("上游缺失、截断或近似，不能计算比较范围")
    out = {}
    for row in rows:
        if not isinstance(row, dict) or not {*spec.keys, spec.value} <= row.keys():
            raise ValueError("上游行缺分组键或度量")
        keys = tuple(row[k] for k in spec.keys)
        if any(type(k) not in (str, int, float, bool, type(None))
               or type(k) is float and not isfinite(k) for k in keys):
            raise ValueError("上游分组键必须是可核对的标量")
        identity = tuple((type(k).__name__, k) for k in keys)
        if identity in out:
            raise ValueError("同一组合键有多行或多个报送状态，不能任选一行")
        value = decimal(row[spec.value])
        if row[spec.value] is not None and (value is None or value < 0):
            raise ValueError("两期度量必须为非负量，缺失保留空值")
        state = "reported" if value is not None else "missing"
        if spec.status:
            status = row.get(spec.status)
            if status != spec.reported:
                if value not in (None, 0):
                    raise ValueError("上游报送状态与非零度量矛盾，未计算")
                value = None
                state = "not_operating" if status == spec.unopened else "missing"
        if any(k is None or isinstance(k, str) and not k.strip() for k in keys):
            state, value = "unkeyed", None
        out[identity] = (value, state)
    return out


def _value_row(key, before, after, spec):
    a, a_state = before.get(key, (None, "missing"))
    b, b_state = after.get(key, (None, "missing"))
    delta = growth = None
    if a is None or b is None:
        state = next((s for s in ("unkeyed", "not_operating") if s in (a_state, b_state)), "missing")
    else:
        delta = b - a
        state = "zero_base" if a == 0 else "small_base" if a < spec.small_base else "ok"
        if state == "ok":
            from .contributions import ratio

            growth = ratio(delta, a)
    return {**dict(zip(spec.keys, (k for _, k in key), strict=True)),
            "before": a, "after": b, "before_state": a_state, "after_state": b_state,
            "delta": delta, "state": state, "state_label": _LABELS[state], "growth_pct": growth}


def compare(inputs: dict, spec: WindowSpec, limit: int | None) -> dict:
    from .contributions import D0, numeric, ratio

    before = inputs.get("before") or {}
    after = inputs.get("after") or {}
    before_rows, after_rows = _read(before, spec), _read(after, spec)
    if signature(before, spec) != signature(after, spec) or any(
        before.get(k) != after.get(k) for k in ("dataset", "engine", "datasetId", "version", "timezone")
    ):
        raise ValueError("两期数据版本、时区、分组或度量口径不一致")
    rows = [_value_row(key, before_rows, after_rows, spec) for key in before_rows.keys() | after_rows.keys()]
    rows.sort(key=lambda r: (r["delta"] is None, -abs(r["delta"] or D0),
                             tuple((type(r[k]).__name__, str(r[k])) for k in spec.keys)))
    comparable = [r for r in rows if r["delta"] is not None]
    count = len(comparable)
    missing = len(rows) - count
    started = sum((r["before"] for r in comparable), D0)
    ended = sum((r["after"] for r in comparable), D0)
    increment = sum((r["delta"] for r in comparable if r["delta"] > 0), D0)
    decrement = sum((-r["delta"] for r in comparable if r["delta"] < 0), D0)
    values = [numeric(v) if count else None for v in (started, ended, ended - started, increment, decrement)]
    def output(row):
        delta = row["delta"]
        return {**row, **{key: numeric(row[key]) for key in ("before", "after", "delta")},
                "increase_pct": ratio(delta, increment) if delta is not None and delta > 0 else None,
                "decrease_pct": ratio(-delta, decrement) if delta is not None and delta < 0 else None}

    anomaly_rows = []
    extras = {}
    if spec.anomaly is not None:
        pct, delta_min = spec.anomaly
        evaluated = 0
        for row in rows:
            if row["state"] != "ok":
                state, label = "not_evaluated", row["state_label"] + "，未判定"
            else:
                evaluated += 1
                delta = row["delta"]
                if abs(delta) >= delta_min and abs(delta) * 100 >= row["before"] * pct:
                    state, label = ("rise", "异常增加候选") if delta > 0 else ("fall", "异常减少候选")
                    anomaly_rows.append(row)
                else:
                    state, label = "below_threshold", "未达两项阈值"
            row.update(anomaly_state=state, anomaly_label=label)
        extras = dict(anomaly_count=len(anomaly_rows), anomaly_evaluated=evaluated,
                      anomaly_not_evaluated=len(rows) - evaluated, anomaly_rows_omitted=max(0, len(anomaly_rows) - limit) if limit is not None else 0,
                      anomaly_min_pct=numeric(pct), anomaly_min_delta=numeric(delta_min))
    visible = [output(row) for row in rows[:limit]]
    summary = dict(group_count=len(rows), comparable_group_count=count, incomparable_group_count=missing,
                   **dict(zip(COMPARED, values, strict=True)),
                   **dict(zip(TOTALS, values if not missing else [None] * len(TOTALS), strict=True)), **extras)
    detail = {"anomalyRows": [output(row) for row in anomaly_rows[:limit]]} if spec.anomaly else {}
    return dict(rows=visible, summaryRows=[summary], **detail, status="partial" if missing else "ok" if rows else "empty",
                reason="有组缺期、未开办或缺分组键，只汇总可比较组" if missing else None,
                complete=not missing, rows_omitted=len(rows) - len(visible), **summary)
