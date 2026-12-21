"""Exact elapsed-duration bins for the existing scoped audit."""
from bisect import bisect_left
from collections import Counter
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation

from terminator.analysis.metrics.standalone.contributions import numeric

EDGES = "duration_distribution_edges"
UNIT = "duration_distribution_unit"
ROWS = "duration_distribution_rows"
SUMMARY = "duration_distribution_summary_rows"
ROW_COUNTS = ("total_denominator", "valid_denominator")
SUMMARY_COUNTS = ("total", "valid", "zero", "overdue", "invalid", "missing_time", "invalid_time", "reversed", "status_excluded")
UNITS = {"hours": (3_600_000_000, "小时"), "minutes": (60_000_000, "分钟")}
PARAMS = {
    EDGES: {"type": "array", "itemType": "string",
            "desc": "可选：依次输入正数切点（最多 20 个）。0 单列，>左且≤右，末档>最后切点，无效单列"},
    UNIT: {"type": "enum", "options": list(UNITS),
           "desc": "切点单位：hours=小时（默认），minutes=分钟。改单位不会换算旧数字；等价换单位时请同步修改所有切点"},
}


@dataclass(frozen=True)
class Spec:
    unit: str
    edges: tuple[Decimal, ...]
    micros: tuple[int, ...]

    @classmethod
    def parse(cls, params):
        if EDGES not in params and UNIT not in params:
            return None
        edges = params.get(EDGES)
        if not isinstance(edges, list) or not 1 <= len(edges) <= 20:
            raise ValueError("时长分箱请选择 1 至 20 个升序正数切点；关闭时长分箱时同时清空切点和单位")
        unit = params.get(UNIT, "hours")
        if not isinstance(unit, str) or unit not in UNITS:
            raise ValueError("时长分箱切点单位请选择 hours（小时）或 minutes（分钟）")
        if params.get("scope", "default") != "default":
            raise ValueError("时长分箱只对当前方案授权取数范围统计")
        parsed, precise = [], []
        scale, _ = UNITS[unit]
        for value in edges:
            try:
                edge = Decimal(str(value)) if type(value) in (str, int, float, Decimal) and len(str(value)) <= 40 else None
            except InvalidOperation:
                edge = None
            if edge is None or not edge.is_finite() or not Decimal("1e-10") <= edge <= 876000 * (UNITS["hours"][0] // scale):
                raise ValueError("时长分箱切点须为可解析的正数，最长 876000 小时")
            numerator, denominator = edge.as_integer_ratio()
            micros, remainder = divmod(numerator * scale, denominator)
            if remainder or (precise and micros <= precise[-1]):
                raise ValueError("时长分箱切点须严格升序、不重复且能精确到微秒")
            parsed.append(edge)
            precise.append(micros)
        return cls(unit, tuple(parsed), tuple(precise))


def _pct(count, denominator):
    return round(count / denominator * 100, 6) if count is not None and denominator else None


def _bins(spec):
    _, unit_label = UNITS[spec.unit]

    def label(value):
        text = format(value, "f")
        return text.rstrip("0").rstrip(".") if "." in text else text

    bounds = (Decimal(0), *spec.edges)
    yield "zero", f"0 {unit_label}", None, Decimal(0)
    for lo, hi in zip(bounds[:-1], bounds[1:], strict=True):
        yield "interval", f"({label(lo)}, {label(hi)}] {unit_label}", lo, hi
    yield "overflow", f"> {label(bounds[-1])} {unit_label}", bounds[-1], None
    yield "invalid", "不计入有效时长", None, None


def matches_exact_scan(spec, rows, exact):
    """Verify the configured partition against the scoped reader's independent total."""
    if spec is None or not isinstance(rows, list) or len(rows) != len(spec.edges) + 3:
        return False
    valid = 0
    for index, (row, (kind, _label, lower, upper)) in enumerate(zip(rows, _bins(spec), strict=True)):
        if (not isinstance(row, dict) or type(row.get("bucket_order")) is not int or row["bucket_order"] != index
                or row.get("kind") != kind or row.get("unit") != spec.unit
                or "lower_exclusive" not in row or row["lower_exclusive"] != numeric(lower)
                or "upper_inclusive" not in row or row["upper_inclusive"] != numeric(upper)
                or type(row.get("count")) is not int or row["count"] < 0
                or type(row.get("total_denominator")) is not int or row["total_denominator"] != exact):
            return False
        if kind != "invalid":
            valid += row["count"]
    return (valid + rows[-1]["count"] == exact
            and all(type(r.get("valid_denominator")) is int and r["valid_denominator"] == valid for r in rows))


class Distribution:
    def __init__(self, spec, limit_micros):
        self.spec = spec
        self.limit_micros = limit_micros
        self.counts = [0] * (len(spec.edges) + 2)  # zero, bounded positive bins, overflow
        self.overdue = [0] * len(self.counts)
        self.invalid = Counter()

    def add(self, business_state, time_state, elapsed):
        if reason := business_state or (time_state if time_state != "valid" else None):
            self.invalid[reason] += 1
            return
        index = 0 if elapsed == 0 else 1 + bisect_left(self.spec.micros, elapsed)
        self.counts[index] += 1
        self.overdue[index] += elapsed > self.limit_micros

    def finish(self):
        valid, invalid = sum(self.counts), sum(self.invalid.values())
        total = valid + invalid
        def make_row(order, kind, label, lower, upper, count, overdue):
            return {
                "bucket_order": order, "kind": kind, "bucket": label, "unit": self.spec.unit,
                "lower_exclusive": numeric(lower), "upper_inclusive": numeric(upper),
                "count": count, "overdue": overdue, "total_denominator": total, "valid_denominator": valid,
                "all_pct": _pct(count, total), "valid_pct": _pct(count, valid) if kind != "invalid" else None,
            }

        rows = [
            make_row(i, kind, title, lo, hi, invalid if kind == "invalid" else self.counts[i],
                     self.overdue[i] if kind != "invalid" and valid else None)
            for i, (kind, title, lo, hi) in enumerate(_bins(self.spec))
        ]
        return {
            ROWS: rows,
            SUMMARY: [{
                "status": "complete" if valid else "no_valid" if total else "empty",
                "status_label": "完整" if valid else "无有效时长" if total else "授权范围没有记录",
                "total": total, "valid": valid, "zero": self.counts[0] if valid else None,
                "overdue": sum(self.overdue) if valid else None, "invalid": invalid,
                "missing_time": self.invalid["start_missing"] + self.invalid["end_missing"],
                "invalid_time": self.invalid["start_invalid"] + self.invalid["end_invalid"],
                "reversed": self.invalid["reversed"],
                "status_excluded": self.invalid["status_ineligible"] + self.invalid["status_missing"],
            }],
        }
