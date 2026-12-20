"""Complete observed quality rows over the duration audit's scoped record scan."""
from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from decimal import Decimal

from terminator.analysis.metrics.standalone.contributions import decimal, docs

AXIS_FIELDS = tuple(f"axis{i}" for i in range(1, 7))
CALENDAR = {"@day", "@month", "@weekday", "@slot"}
FLAGS = ("matched", "timely", "resolved")
COUNTS = ("count", "valid_duration", "overdue", "time_reversed", "time_equal", "time_missing", "time_invalid")
OPTIONAL_COUNTS = ("completed", "valid_score", "low_score", *FLAGS)
VALUES = ("mean_hours", "mean_score", "overdue_pct", "low_score_pct", *(f"{flag}_pct" for flag in FLAGS))
MAX_GROUPS = 150_000

PARAMS = {
    "duration_quality_axes": docs("array", "完整质量按 1–6 个字段分组；可用 @day/@month/@weekday/@slot", itemType="string"),
    "duration_quality_score_field": docs("string", "可选：原始评分字段", fieldType="not_datetime"),
    "duration_quality_score_min": docs("number", "有效评分最小值（含），默认 1"),
    "duration_quality_score_max": docs("number", "有效评分最大值（含），默认 5"),
    "duration_quality_low_max": docs("number", "低评分上界（含），默认 4.5"),
}
for flag, label in zip(FLAGS, ("主题命中", "及时", "解决"), strict=True):
    PARAMS[f"duration_quality_{flag}_field"] = docs("string", "可选：" + label + "状态字段", fieldType="not_datetime")
    PARAMS[f"duration_quality_{flag}_values"] = docs("array", label + "状态值（布尔填 true；只填字段也默认 true）",
                                                   itemType="string")


def _text(value):
    return isinstance(value, str) and 0 < len(value) <= 255 and value == value.strip() and value.isprintable()


@dataclass(frozen=True)
class QualitySpec:
    axes: tuple[str, ...]
    flags: dict[str, tuple[str, frozenset[str]]]
    score: str | None
    score_min: Decimal
    score_max: Decimal
    low_max: Decimal

    @classmethod
    def parse(cls, params, profile=None):
        if not any(key in params for key in PARAMS):
            return None
        axes = params.get("duration_quality_axes")
        if (not isinstance(axes, list) or not 1 <= len(axes) <= len(AXIS_FIELDS)
                or not all(_text(axis) for axis in axes) or len(set(axes)) != len(axes)
                or any(axis.startswith("@") and axis not in CALENDAR for axis in axes)):
            raise ValueError("完整质量请选择 1–6 个不同字段或明确的时间轴")
        if params.get("scope", "default") != "default":
            raise ValueError("完整质量只对当前方案授权取数范围统计")
        flags = {}
        for flag in FLAGS:
            field = params.get(f"duration_quality_{flag}_field")
            values = params.get(f"duration_quality_{flag}_values", ["true"] if field else [])
            if not isinstance(values, list) or len(values) > 32 or not all(_text(v) for v in values):
                raise ValueError("质量标记值须为有效文本列表")
            if bool(field) != bool(values) or field is not None and not _text(field):
                raise ValueError("质量标记字段须搭配至少一个状态值")
            if field:
                flags[flag] = field, frozenset(values)
        score = params.get("duration_quality_score_field")
        if (score is not None and not _text(score)
                or not score and any(key in params for key in ("duration_quality_score_min", "duration_quality_score_max",
                                                               "duration_quality_low_max"))):
            raise ValueError("要配置评分区间须选择有效的评分字段")
        names = ("duration_quality_score_min", "duration_quality_score_max", "duration_quality_low_max")
        minimum, maximum, low = (decimal(params.get(name, default)) for name, default in zip(names, (1, 5, 4.5), strict=True))
        if None in (minimum, maximum, low) or not minimum <= low <= maximum:
            raise ValueError("有效评分上下界和低评分闭区间不一致")
        result = cls(tuple(axes), flags, score, minimum, maximum, low)
        if profile and not set(result.source_fields()) <= set(profile.get("field_types") or {}):
            raise ValueError("完整质量只选择当前方案已声明的分组与质量字段")
        return result

    def source_fields(self):
        return [*(axis for axis in self.axes if axis not in CALENDAR),
                *(value[0] for value in self.flags.values()), *([self.score] if self.score else [])]


def _metric(value):
    return round(float(value), 6) if value is not None else None


class Tally:
    def __init__(self):
        self.counts = Counter()
        self.score_sum = Decimal(0)
        self.micros = 0

    def add(self, flags, score, completed, state, elapsed, limit):
        c = self.counts
        c["count"] += 1
        c.update(flags)
        if score is not None:
            c["valid_score"] += 1
            self.score_sum += score[0]
            c["low_score"] += score[1]
        c["completed"] += completed is True
        c["time_reversed"] += state == "reversed"
        c["time_equal"] += elapsed == 0
        c["time_missing"] += state.endswith("_missing")
        c["time_invalid"] += state.endswith("_invalid")
        if completed is not False and elapsed is not None and elapsed >= 0:
            c["valid_duration"] += 1
            c["overdue"] += elapsed > limit
            self.micros += elapsed

    def dump(self, rules, has_status):
        c = self.counts
        def pct(part, whole):
            return _metric(Decimal(c[part] * 100) / c[whole]) if c[whole] else None

        return {
            **{k: c[k] for k in COUNTS},
            "completed": c["completed"] if has_status else None,
            "valid_score": c["valid_score"] if rules.score else None, "low_score": c["low_score"] if rules.score else None,
            "mean_score": _metric(self.score_sum / c["valid_score"]) if c["valid_score"] else None,
            "low_score_pct": pct("low_score", "valid_score"),
            "mean_hours": _metric(Decimal(self.micros) / (c["valid_duration"] * 3_600_000_000)) if c["valid_duration"] else None,
            "overdue_pct": pct("overdue", "valid_duration"),
            **{k: c[k] if k in rules.flags else None for k in FLAGS},
            **{f"{k}_pct": pct(k, "count") if k in rules.flags else None for k in FLAGS},
        }


class Cube:
    def __init__(self, rules, has_status, limit):
        self.rules, self.has_status, self.limit = rules, has_status, limit
        self.groups = {}
        self.total = Tally()

    def add(self, fields, label, calendar, completed, state, elapsed):
        rules = self.rules
        key = tuple(calendar[axis] if axis in CALENDAR else label(fields(axis)) for axis in rules.axes)
        if key not in self.groups:
            if len(self.groups) >= MAX_GROUPS:
                raise ValueError("质量分组过多，请缩小范围；未返回截断结果")
            self.groups[key] = Tally()
        flags = [metric for metric, (field, accepted) in rules.flags.items() if label(fields(field)) in accepted]
        score = decimal(fields(rules.score)) if rules.score else None
        score = ((score, score <= rules.low_max) if score is not None and rules.score_min <= score <= rules.score_max else None)
        for tally in (self.total, self.groups[key]):
            tally.add(flags, score, completed, state, elapsed, self.limit)

    def finish(self):
        columns = AXIS_FIELDS[:len(self.rules.axes)]
        groups = sorted(self.groups, key=lambda key: tuple((value is None, str(value)) for value in key))
        return {
            "quality_detail_rows": [
                {**dict(zip(columns, key, strict=True)), **self.groups[key].dump(self.rules, self.has_status)}
                for key in groups
            ],
            "quality_summary_rows": [self.total.dump(self.rules, self.has_status)],
        }
