"""Complete observed quality rows over the duration audit's scoped record scan."""
from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from decimal import Decimal

from terminator.analysis.metrics.standalone.contributions import decimal, docs, numeric

AXIS_FIELDS = tuple(f"axis{i}" for i in range(1, 7))
CALENDAR = {"@day", "@month", "@weekday", "@slot"}
FLAGS = ("matched", "timely", "resolved")
COUNTS = ("count", "valid_duration", "overdue", "time_reversed", "time_equal", "time_missing", "time_invalid")
OPTIONAL_COUNTS = ("completed", "valid_score", "low_score", *FLAGS)
VALUES = ("mean_hours", "mean_score", "overdue_pct", "low_score_pct", *(f"{flag}_pct" for flag in FLAGS))
MAX_GROUPS = 150_000
MAX_EVIDENCE_ROWS = 50_000
LOW_MODE = "duration_quality_low_detail"
LOW_LIMIT = "duration_quality_low_detail_limit"
MISSING = "duration_quality_region_missing"
MISSING_FIELDS = "duration_quality_missing_fields"
LOW_SUMMARY = ("low_total", "rows_returned", "rows_omitted")
MISSING_COUNTS = ("observed", "missing_count", "present_count")


def needs_observed_quality(params):
    return params.get(LOW_MODE) in ("full", "sample") or params.get(MISSING) is True

PARAMS = {
    "duration_quality_axes": docs("array", "完整质量按 1–6 个字段分组；可用 @day/@month/@weekday/@slot", itemType="string"),
    "duration_quality_score_field": docs("string", "可选：原始评分字段", fieldType="not_datetime"),
    "duration_quality_score_min": docs("number", "有效评分最小值（含），默认 1"),
    "duration_quality_score_max": docs("number", "有效评分最大值（含），默认 5"),
    "duration_quality_low_max": docs("number", "低评分上界（含），默认 4.5"),
    LOW_MODE: docs("enum", "低分脱敏明细：可选全量或扫描样本", options=["full", "sample"]),
    LOW_LIMIT: docs("integer", "低分明细上限，超过上限不冒充全量"),
    MISSING: docs("boolean", "按已有地区字段核对各列的缺失数"),
    MISSING_FIELDS: docs("array", "可选：另计缺失的字段，不读取到成品", itemType="string"),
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
    low_mode: str | None
    low_limit: int
    missing_region: str | None
    missing_roles: dict[str, str | None]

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
        mode, limit = params.get(LOW_MODE), params.get(LOW_LIMIT, 10_000)
        if mode not in (None, "full", "sample") or (mode is not None and not score):
            raise ValueError("低分明细需配置评分列，并选择全量或样本")
        if type(limit) is not int or not 1 <= limit <= MAX_EVIDENCE_ROWS or (LOW_LIMIT in params and mode is None):
            raise ValueError(f"启用低分明细后，行数上限应为 1 至 {MAX_EVIDENCE_ROWS}")
        missing = params.get(MISSING, False)
        extra = params.get(MISSING_FIELDS, [])
        if type(missing) is not bool or not isinstance(extra, list) or len(extra) > 20 or not all(_text(k) for k in extra):
            raise ValueError("地区缺失核对须使用开关和最多 20 个有效字段名")
        if len(set(extra)) != len(extra) or (extra and not missing):
            raise ValueError("启用地区缺失核对后才能选择不重复的额外字段")
        region = params.get("duration_region_field")
        if missing and not _text(region):
            raise ValueError("地区缺失核对请选择地区字段")
        roles = {
            "开始时间": params.get("duration_start_field"), "结束时间": params.get("duration_end_field"),
            "业务状态": params.get("duration_status_field"), "评分": score,
            **{label: flags[flag][0] if flag in flags else None
               for flag, label in zip(FLAGS, ("主题命中", "及时", "解决"), strict=True)},
        } if missing else {}
        roles.update({f"字段：{field}": field for field in extra if field not in roles.values()})
        result = cls(tuple(axes), flags, score, minimum, maximum, low, mode, limit,
                     region if missing else None, roles)
        if profile and not set(result.source_fields()) <= set(profile.get("field_types") or {}):
            raise ValueError("完整质量只选择当前方案已声明的分组与质量字段")
        return result

    def source_fields(self):
        return [*(axis for axis in self.axes if axis not in CALENDAR),
                *(value[0] for value in self.flags.values()), *([self.score] if self.score else []),
                *(field for field in self.missing_roles.values() if field),
                *([self.missing_region] if self.missing_region else [])]


def _metric(value):
    return round(float(value), 6) if value is not None else None


def tally_inputs(flags, completed, state, elapsed, limit, weight=1):
    """Project additive effects once; all affected groups keep the original score order."""
    effects = ["count", *flags]
    if completed is True:
        effects.append("completed")
    if state == "reversed":
        effects.append("time_reversed")
    elif state.endswith("_missing"):
        effects.append("time_missing")
    elif state.endswith("_invalid"):
        effects.append("time_invalid")
    if elapsed == 0:
        effects.append("time_equal")
    valid = completed is not False and elapsed is not None and elapsed >= 0
    if valid:
        effects.append("valid_duration")
        if elapsed > limit:
            effects.append("overdue")
    return effects, elapsed * weight if valid else 0


class Tally:
    __slots__ = ("counts", "score_sum", "micros")

    def __init__(self):
        self.counts = Counter()
        self.score_sum = Decimal(0)
        self.micros = 0

    def add_prepared(self, effects, micros, score, weight):
        c = self.counts
        for key in effects:
            c[key] += weight
        if score is not None:
            c["valid_score"] += 1
            self.score_sum += score[0]
            c["low_score"] += score[1]
        self.micros += micros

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


class SharedQualityLimit(RuntimeError):
    """Allow the executor to use ordinary bounded collectors on the same source view."""


class Cube:
    def __init__(self, rules, has_status, limit):
        self.rules, self.has_status, self.limit = rules, has_status, limit
        self.groups = {}
        self.total = Tally()
        self.low_rows = []
        self.region_columns = {}
        self.missing_fields = tuple(dict.fromkeys(field for field in rules.missing_roles.values() if field))

    def add(self, fields, label, calendar, completed, state, elapsed):
        rules = self.rules
        key = tuple(calendar[axis] if axis in CALENDAR else label(fields(axis)) for axis in rules.axes)
        if key not in self.groups:
            if len(self.groups) >= MAX_GROUPS:
                raise ValueError("质量分组过多，请缩小范围；未返回截断结果")
            self.groups[key] = Tally()
        flags, score = self.measurement(fields, label)
        effects, micros = tally_inputs(flags, completed, state, elapsed, self.limit)
        for tally in (self.total, self.groups[key]):
            tally.add_prepared(effects, micros, score, 1)
        if rules.low_mode and score is not None and score[1] and len(self.low_rows) < rules.low_limit:
            # No source text, IDs, row positions or original classification are copied.
            self.low_rows.append({"month": calendar["@month"], "score": numeric(score[0]),
                                  "at_upper_bound": score[0] == rules.low_max})
        if rules.missing_region:
            region = label(fields(rules.missing_region))
            if region not in self.region_columns:
                if (len(self.region_columns) + 1) * len(rules.missing_roles) > MAX_GROUPS:
                    raise ValueError("地区缺失核对分组过多，请缩小范围；未返回截断结果")
                self.region_columns[region] = [0, Counter()]
            stat = self.region_columns[region]
            stat[0] += 1
            for field in self.missing_fields:
                value = fields(field)
                if value is None or isinstance(value, str) and not value.strip():
                    stat[1][field] += 1

    def measurement(self, fields, label):
        rules = self.rules
        flags = tuple(metric for metric, (field, accepted) in rules.flags.items() if label(fields(field)) in accepted)
        score = decimal(fields(rules.score)) if rules.score else None
        return flags, ((score, score <= rules.low_max)
                       if score is not None and rules.score_min <= score <= rules.score_max else None)

    def add_shared(self, key, effects, micros, score, weight, remaining):
        tally = self.groups.get(key)
        if tally is None:
            if remaining[0] == 0:
                raise SharedQualityLimit("共享质量分组达到内存预算")
            remaining[0] -= 1
            tally = self.groups[key] = Tally()
        tally.add_prepared(effects, micros, score, weight)

    def finish(self):
        columns = AXIS_FIELDS[:len(self.rules.axes)]
        groups = sorted(self.groups, key=lambda key: tuple((value is None, str(value)) for value in key))
        result = {
            "quality_detail_rows": [
                {**dict(zip(columns, key, strict=True)), **self.groups[key].dump(self.rules, self.has_status)}
                for key in groups
            ],
            "quality_summary_rows": [self.total.dump(self.rules, self.has_status)],
        }
        if self.rules.low_mode:
            total = self.total.counts["low_score"]
            status = ("sample" if self.rules.low_mode == "sample"
                      else "over_limit" if total > self.rules.low_limit else "full")
            rows = [] if status == "over_limit" else sorted(
                self.low_rows, key=lambda row: (row["month"] is None, row["month"] or "", row["score"])
            )
            if status == "sample":
                result["quality_low_score_sample_rows"] = rows
            else:
                result["quality_low_score_rows"] = rows
            result["quality_low_score_summary"] = [{
                "status": status, "low_total": total, "rows_returned": len(rows), "rows_omitted": total - len(rows),
                "low_upper_inclusive": numeric(self.rules.low_max),
                "note": {
                    "full": "完整授权范围内的低评分记录；不含来源标识或正文。",
                    "sample": "只给按扫描顺序截取的样本，不当作全量；总数仍按完整范围计算。",
                    "over_limit": "超过全量明细上限，未返回部分明细；请缩小范围或提高上限。",
                }[status],
            }]
            if status != "full":
                published = "quality_low_score_sample_rows" if status == "sample" else "quality_low_score_rows"
                result["truncatedRowSets"] = [published]
                # Formal workbooks and historical run receipts use per-row-set coverage,
                # so leave the complete quality and missing-column tables untouched.
                result["rowset_coverage"] = {published: "limited", "quality_low_score_rows": "limited"}
        if self.rules.missing_region:
            result["quality_region_missing_rows"] = [
                {"region": region, "role": role, "field": field, "observed": observed,
                 "missing_count": counts[field] if field else None,
                 "present_count": observed - counts[field] if field else None,
                 "state": "observed" if field else "not_configured"}
                for region, (observed, counts) in sorted(self.region_columns.items(), key=lambda item: (item[0] is None, item[0] or ""))
                for role, field in self.rules.missing_roles.items()
            ]
        return result
