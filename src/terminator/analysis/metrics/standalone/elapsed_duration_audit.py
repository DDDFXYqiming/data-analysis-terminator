"""Recompute auditable elapsed-time counts from the original input records."""
from __future__ import annotations

from collections import Counter, defaultdict
from copy import deepcopy
from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import Decimal
import json
from math import isfinite
from operator import itemgetter
import re

from terminator.analysis.metrics.standalone._record_scan import RecordCollector, SharedPage, scan_query
from terminator.analysis.metrics.standalone import duration_distribution, duration_quality_cube as quality_cube, same_record_signals as joint_signals
from terminator.analysis.metrics.standalone.duration_review import Review, ReviewRules
from terminator.analysis.portable.definition import input_datetime, instant, offset_minutes
from terminator.data.legacy_compact_datetime import compact_clock

_FIELDS = ("duration_start_field", "duration_end_field", "duration_status_field",
           "duration_month_field", "duration_region_field", "duration_category_field", "duration_flag_field",
           "duration_topic_field", "duration_exclude_field", "duration_evidence_field")
_BUCKET_LIMIT = 150_000
_REASONS = {
    "status_missing": "业务状态为空", "status_ineligible": "业务状态不符合",
    "start_missing": "缺开始时间", "start_invalid": "开始时间无法解析或无时分",
    "end_missing": "缺结束时间", "end_invalid": "结束时间无法解析或无时分",
    "reversed": "结束早于开始", "valid": "起止有效",
}


def _label(value):
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, float) and isfinite(value) and value.is_integer():
        return str(int(value))
    if isinstance(value, (str, int)) or isinstance(value, float) and isfinite(value):
        return str(value).strip() or None
    return None


def _empty(value):
    return value is None or isinstance(value, str) and not value.strip()


def _source_value(source, field):
    if field in source:
        return source[field]
    current = source
    for part in field.split(".") if field else ():
        if not isinstance(current, dict) or part not in current:
            return None
        current = current[part]
    return current if field else None


_SECOND_CLOCK = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}[ T][0-9]{2}:[0-9]{2}:[0-9]{2}")


def _time(value, offset, delta=None):
    # The fixed-offset rule was validated at collector creation. Use the
    # exact intersection of the legacy parser's second-resolution ISO forms.
    # Offset, fractional, compact and alternate date inputs keep their path.
    if delta is not None and isinstance(value, str):
        value = value.strip()
        if len(value) == 19 and _SECOND_CLOCK.fullmatch(value):
            try:
                parsed = datetime.fromisoformat(value)
                return parsed - delta if delta else parsed
            except (ValueError, OverflowError):
                return None
    if isinstance(value, datetime):
        text = value.isoformat()
    elif (compact := compact_clock(value)) is not None:
        text = compact.isoformat()
    elif isinstance(value, str):
        text = value.strip()
    else:
        return None
    try:
        text = input_datetime(text)
        if len(text) <= 10:
            return None  # A date alone cannot substantiate an hourly duration.
        return instant(text, offset)
    except (ValueError, OverflowError):
        return None


def _month(value):
    text = _label(value) or ""
    match = re.fullmatch(r"(\d{4})-?(0[1-9]|1[0-2])", text)
    if match and int(match[1]):
        return f"{match[1]}-{match[2]}"
    # A calendar date is acceptable as a month source, but not as an elapsed timestamp.
    try:
        if len(text) > 7:
            return datetime.fromisoformat(input_datetime(text).replace("Z", "+00:00")).date().isoformat()[:7]
    except ValueError:
        pass
    return None


@dataclass(frozen=True)
class Rules:
    start: str
    end: str
    status: str | None
    month: str | None
    region: str | None
    category: str | None
    flag: str | None
    accepted: frozenset[str]
    hours: float | int
    limit_micros: Decimal
    basis: str
    offset: str
    local_delta: timedelta
    slot_hours: int
    review: ReviewRules | None
    quality: quality_cube.QualitySpec | None
    distribution: duration_distribution.Spec | None

    @classmethod
    def parse(cls, params, profile):
        fields = [params.get(key) for key in _FIELDS]
        if any(value is not None and (not isinstance(value, str) or not value.strip()) for value in fields):
            raise ValueError("建立时长核对时，请从方案选择有效字段")
        start, end, status, month, region, category, flag = fields[:7]
        if not start or not end or start == end:
            raise ValueError("请分别选择不同的开始和结束时间字段")
        raw = params.get("duration_status_values", [])
        if not isinstance(raw, list) or any(not isinstance(value, str) or not value.strip() for value in raw):
            raise ValueError("有效业务状态值须为非空文本列表")
        if bool(status) != bool(raw):
            raise ValueError("筛选业务状态时须同时选择状态字段和有效状态值")
        accepted = frozenset(value.strip() for value in raw)
        hours = params.get("duration_limit_hours", 24)
        if type(hours) not in (int, float) or not 0 <= hours <= 876000:
            raise ValueError("超时阈值小时数须在 0 至 876000 之间")
        basis = params.get("duration_denominator", "valid_only")
        if basis not in ("valid_only", "all_rows"):
            raise ValueError("超时率分母请选择有效时长行或全部取数行")
        offset = params.get("duration_timezone") or profile.get("timezone") or "UTC"
        if not isinstance(offset, str):
            raise ValueError("时区请明确填 UTC 或固定偏移")
        delta = timedelta(minutes=offset_minutes(offset))
        slot = params.get("duration_slot_hours", 6)
        if type(slot) is not int or slot not in (1, 2, 3, 4, 6, 8, 12, 24):
            raise ValueError("时段小时数须整除 24，例如 6")
        return cls(start, end, status, month, region, category, flag, accepted, hours,
                   Decimal(str(hours)) * 3_600_000_000, basis, offset, delta, slot, ReviewRules.parse(params),
                   quality_cube.QualitySpec.parse(params, profile), duration_distribution.Spec.parse(params))


@dataclass
class Tally:
    total: int = 0
    valid: int = 0
    exceeded: int = 0

    def add(self, valid, exceeded, weight=1):
        self.total += weight
        self.valid += weight if valid else 0
        self.exceeded += weight if exceeded else 0

    def result(self, basis):
        denominator = self.valid if basis == "valid_only" else self.total
        return {
            "total": self.total, "valid": self.valid, "overdue": self.exceeded,
            "within_limit": self.valid - self.exceeded, "excluded": self.total - self.valid,
            "denominator": denominator, "overdue_pct": round(self.exceeded / denominator * 100, 2) if denominator else None,
        }


def _time_reason(raw_start, raw_end, start, end):
    if start is None:
        return "start_missing" if _empty(raw_start) else "start_invalid"
    if end is None:
        return "end_missing" if _empty(raw_end) else "end_invalid"
    return "reversed" if end < start else "valid"


def _calendar(local, slot_hours):
    if local is None:
        return None, None, None, None
    weekday = local.isoweekday()
    first = (local.hour // slot_hours) * slot_hours
    return local.date().isoformat()[:7], weekday, "weekend" if weekday >= 6 else "workday", f"{first:02d}:00–{first + slot_hours:02d}:00"


def _elapsed_micros(start, end):
    diff = end - start
    return (diff.days * 86400 + diff.seconds) * 1_000_000 + diff.microseconds


def _order(value):
    return (value is None, value)


def _axis_label(axis, value):
    if value is None:
        return "未分组"
    if axis == "weekday":
        return "周" + "一二三四五六日"[value - 1]
    if axis == "day_type":
        return "周末" if value == "weekend" else "工作日"
    return str(value)


class Module:
    module = "elapsed_duration_audit"
    PARAM_SCHEMA = {
        "duration_start_field": {"type": "string", "desc": "开始时间字段（需有时分）", "required": True, "fieldType": "any"},
        "duration_end_field": {"type": "string", "desc": "结束时间字段（需有时分）", "required": True, "fieldType": "any"},
        "duration_status_field": {"type": "string", "desc": "业务状态字段（不选则不限）", "fieldType": "any"},
        "duration_status_values": {"type": "array", "itemType": "string", "desc": "计入的业务状态值"},
        "duration_month_field": {"type": "string", "desc": "统计月份字段（不选则按开始时间归月）", "fieldType": "any"},
        "duration_region_field": {"type": "string", "desc": "省份或地区字段", "fieldType": "not_datetime"},
        "duration_category_field": {"type": "string", "desc": "分类字段", "fieldType": "not_datetime"},
        "duration_flag_field": {"type": "string", "desc": "原始及时标记字段（仅供对照）", "fieldType": "any"},
        "duration_topic_field": {"type": "string", "desc": "按地区与主题复核倒挂（可选）", "fieldType": "not_datetime"},
        "duration_exclude_field": {"type": "string", "desc": "前后复算的剔除标记字段", "fieldType": "not_datetime"},
        "duration_exclude_values": {"type": "array", "itemType": "string",
                                    "desc": "剔除的标记值（布尔填 true 或 false；空标记保留）"},
        "duration_evidence_field": {"type": "string", "desc": "仅展示该脱敏证据编号（不要选择原始工单或正文）",
                                     "fieldType": "not_datetime"},
        "duration_evidence_limit": {"type": "integer", "desc": "最多展示多少条倒挂证据（默认 20）"},
        "duration_limit_hours": {"type": "number", "desc": "严格超过几小时算超时", "default": 24},
        "duration_denominator": {"type": "enum", "options": ["valid_only", "all_rows"], "desc": "超时率分母", "default": "valid_only"},
        "duration_timezone": {"type": "string", "desc": "时区（UTC 或 +08:00 等固定偏移）"},
        "duration_slot_hours": {"type": "integer", "desc": "从零点起每个时段的小时数", "default": 6},
        **quality_cube.PARAMS,
        **joint_signals.DURATION_PARAMS,
        **duration_distribution.PARAMS,
        "scope": {"type": "enum", "options": ["default", "all"], "desc": "取数范围"},
    }
    PARAM_KEYS = tuple(PARAM_SCHEMA)

    def required_scan_field(self, definition):
        return definition.text_param("duration_start_field")

    def scan_fields(self, definition):
        raw = [definition.params[key] for key in _FIELDS if definition.params.get(key)]
        quality = quality_cube.QualitySpec.parse(definition.params)
        joint = (joint_signals.DurationJoint(definition.params)
                 if joint_signals.enabled(definition.params,joint_signals.DURATION_MODE,joint_signals.DURATION_PARAMS) else None)
        return list(dict.fromkeys([*raw, *(quality.source_fields() if quality else ()), *(joint.fields() if joint else ())]))

    def requires_exact_scan(self, definition):
        return ("duration_quality_axes" in definition.params or duration_distribution.EDGES in definition.params
                or definition.params.get(joint_signals.DURATION_MODE) is True)

    def build_query(self, definition, context):
        data = context.get("data_profile") or {}
        Rules.parse(definition.params, data)
        if joint_signals.enabled(definition.params,joint_signals.DURATION_MODE,joint_signals.DURATION_PARAMS):
            joint_signals.DurationJoint(definition.params, data)
        fields = self.scan_fields(definition)
        if data.get("connected_read_only") is True and not set(fields) <= set(data.get("field_types") or {}):
            raise ValueError("起止及核对字段必须来自当前授权连接方案")
        return scan_query(context, fields)

    def normalize(self, definition, response, context):
        return self.normalize_pages(definition, [response["hits"]["hits"]], context)

    def normalize_pages(self, definition, pages, context):
        collector = self.record_collector(definition, context)
        measure = context.get("_scan_measure")
        if measure is None:
            for page in pages:
                collector.consume(page)
            return collector.finish()
        for page in pages:
            measure("consume", collector.consume, page)
        return measure("finish", collector.finish)

    def duration_family_key(self, definition, context):
        params = definition.params
        if "duration_quality_axes" not in params:
            return None
        r = Rules.parse(params, context.get("data_profile") or {})
        q = r.quality
        if (not q or q.low_mode or q.missing_region or r.review or r.distribution
                or params.get(joint_signals.DURATION_MODE) is True):
            return None
        return json.dumps({k: v for k, v in params.items() if k != "duration_quality_axes"},
                          ensure_ascii=False, sort_keys=True, separators=(",", ":"))

    def record_family(self, definitions, context, fields):
        return self.record_collector(definitions[0], context, family=definitions, fields=fields)

    def record_collector(self, definition, context, *, family=(), fields=()):
        r = Rules.parse(definition.params, context.get("data_profile") or {})
        joint = (joint_signals.DurationJoint(definition.params,context.get("data_profile") or {})
                 if joint_signals.enabled(definition.params,joint_signals.DURATION_MODE,joint_signals.DURATION_PARAMS) else None)
        overall = Tally()
        exclusions = Counter()
        quality = Counter()
        by_dimension = {name: defaultdict(Tally) for name in (
            "month", "region", "category", "weekday", "day_type", "slot", "flag",
        )}
        crossings = defaultdict(Tally)
        review = Review(r.review) if r.review else None
        cube = quality_cube.Cube(r.quality, bool(r.status), r.limit_micros) if r.quality else None
        distribution = duration_distribution.Distribution(r.distribution, r.limit_micros) if r.distribution else None
        local_snapshot = (context.get("data_profile") or {}).get("engine") == "duckdb"
        family_cubes = {}
        if family:
            signature = self.duration_family_key(definition, context)
            if signature is None or any(self.duration_family_key(item, context) != signature for item in family):
                raise ValueError("时长共享只允许完全相同的统计口径")
            family_cubes[definition.id] = cube
            by_axes = {cube.rules.axes: cube}
            for item in family[1:]:
                spec = quality_cube.QualitySpec.parse(item.params)
                if spec.axes not in by_axes:
                    extra = by_axes[spec.axes] = quality_cube.Cube(spec, bool(r.status), r.limit_micros)
                    extra.total = cube.total
                family_cubes[item.id] = by_axes[spec.axes]
        unique_cubes = tuple(dict.fromkeys(family_cubes.values()))
        family_axes = tuple(dict.fromkeys(axis for c in unique_cubes for axis in c.rules.axes))
        variants = [(variant, itemgetter(*(family_axes.index(a) for a in variant.rules.axes)),
                     len(variant.rules.axes) == 1) for variant in unique_cubes]
        remaining = [quality_cube.MAX_GROUPS]

        def parse(hit):
            row = hit.get("_source") or {}
            raw_start, raw_end = _source_value(row, r.start), _source_value(row, r.end)
            start, end = _time(raw_start, r.offset, r.local_delta), _time(raw_end, r.offset, r.local_delta)
            time_state = _time_reason(raw_start, raw_end, start, end)
            elapsed = _elapsed_micros(start, end) if start is not None and end is not None else None
            # Imported DuckDB datetimes are already UTC; only the optional
            # modern audits use this basis, not the original base totals.
            astart = _time(raw_start, "UTC") if local_snapshot and isinstance(raw_start, datetime) else start
            aend = _time(raw_end, "UTC") if local_snapshot and isinstance(raw_end, datetime) else end
            if astart is start and aend is end:
                return start, time_state, elapsed, astart, aend, time_state, elapsed
            audit_state = _time_reason(raw_start, raw_end, astart, aend)
            audit_elapsed = _elapsed_micros(astart, aend) if astart is not None and aend is not None else None
            return start, time_state, elapsed, astart, aend, audit_state, audit_elapsed

        def consume_one(row, parts, weight=1):
            start, time_state, elapsed_base, audit_start, audit_end, audit_state, elapsed = parts
            quality[time_state] += weight
            status = _label(_source_value(row, r.status)) if r.status else None
            business_state = ("status_missing" if status is None else "status_ineligible") if r.status and status not in r.accepted else None
            reason = business_state or time_state
            valid = reason == "valid"
            exceeded = valid and elapsed_base > r.limit_micros
            overall.add(valid, exceeded, weight)
            if not valid:
                exclusions[reason] += weight
            try:
                local_start = start + r.local_delta if start is not None else None
            except OverflowError:
                local_start = None
            derived_month, weekday, day_type, slot = _calendar(local_start, r.slot_hours)
            month = _month(_source_value(row, r.month)) if r.month else derived_month
            region = _label(_source_value(row, r.region)) if r.region else None
            category = _label(_source_value(row, r.category)) if r.category else None
            if review is not None and business_state is None:
                # DuckDB datetime columns are already stored as UTC instants.
                # Explicitly preserve that basis in the new evidence without
                # changing earlier duration and calendar results.
                review_start, review_end, review_state = audit_start, audit_end, audit_state
                review_month = month
                if r.month is None and review_start is not start:
                    try:
                        review_month = (review_start + r.local_delta).date().isoformat()[:7] if review_start else None
                    except OverflowError:
                        review_month = None
                topic = _label(_source_value(row, r.review.topic))
                marker = _label(_source_value(row, r.review.marker))
                evidence = _label(_source_value(row, r.review.evidence)) if review_state == "reversed" else None
                review.add((review_month, region, topic), review_state, marker, evidence, review_start, review_end)
            if cube is not None or distribution is not None or joint is not None:
                if joint is not None:
                    def local(dt):
                        try:
                            return dt + r.local_delta if dt is not None else None
                        except OverflowError:
                            return None
                    joint.add(region, month, local(audit_start), local(audit_end),
                              lambda f: _source_value(row, f), _label)
                if distribution is not None:
                    distribution.add(business_state, audit_state, elapsed)
                if cube is not None:
                    if audit_start is start:
                        cube_local = local_start
                        bucket_month, bucket_weekday, bucket_slot = derived_month, weekday, slot
                    else:
                        try:
                            cube_local = audit_start + r.local_delta if audit_start is not None else None
                        except OverflowError:
                            cube_local = None
                        bucket_month, bucket_weekday, _, bucket_slot = _calendar(cube_local, r.slot_hours)
                    calendar = {"@day": cube_local.date().isoformat() if cube_local is not None else None,
                                "@month": month if r.month else bucket_month, "@weekday": bucket_weekday, "@slot": bucket_slot}
                    completed = business_state is None if r.status else None
                    if family:
                        flags, score = cube.measurement(lambda f: _source_value(row, f), _label)
                        effects, micros = quality_cube.tally_inputs(flags, completed, audit_state, elapsed,
                                                                   r.limit_micros, weight)
                        cube.total.add_prepared(effects, micros, score, weight)
                        labels = tuple(calendar[axis] if axis in quality_cube.CALENDAR else
                                       _label(_source_value(row, axis)) for axis in family_axes)
                        for variant, select, single in variants:
                            key = select(labels)
                            variant.add_shared((key,) if single else key, effects, micros, score, weight, remaining)
                    else:
                        cube.add(lambda field: _source_value(row, field), _label, calendar,
                                 completed, audit_state, elapsed)
            dimensions = {"month": month, "region": region, "category": category, "weekday": weekday,
                          "day_type": day_type, "slot": slot}
            if r.flag:
                dimensions["flag"] = _label(_source_value(row, r.flag))
            for axis, value in dimensions.items():
                by_dimension[axis][value].add(valid, exceeded, weight)
            key = (month, region, category, weekday, slot)
            if key not in crossings and len(crossings) >= _BUCKET_LIMIT:
                raise ValueError("交叉统计分组过多，缩小取数范围后重新试跑；未返回截断结果")
            crossings[key].add(valid, exceeded, weight)


        def consume(page, times=None):
            parsed = ((hit, parse(hit)) for hit in page) if times is None else zip(page, times, strict=True)
            for hit, parts in parsed:
                consume_one(hit.get("_source") or {}, parts)

        def consume_family(page):
            # Weight only byte-preserving scalars of the exact selected
            # projection, and only for order-insensitive additive outputs.
            # No raw keys escape this page or change an evidence sampler.
            # Decimal score totals retain the old sequence and operation
            # order, including arbitrary-scale inputs with context rounding.
            if r.quality.score:
                for hit in page:
                    consume_one(hit.get("_source") or {}, parse(hit))
                return
            repeated = {}
            for hit in page:
                row = hit.get("_source") or {}
                values = tuple(_source_value(row, field) for field in fields)
                if not all(type(value) in (str, int, bool, type(None)) for value in values):
                    consume_one(row, parse(hit))
                    continue
                key = tuple((type(value), value) for value in values)
                observation = repeated.get(key)
                if observation is None:
                    repeated[key] = [hit, 1]
                else:
                    observation[1] += 1
            for hit, weight in repeated.values():
                consume_one(hit.get("_source") or {}, parse(hit), weight)

        def reasons(counts):
            return [{"reason_code": key, "reason": _REASONS[key], "count": count}
                    for key, count in sorted(counts.items())]

        base_result = None

        def finish(mid=None):
            nonlocal base_result
            if family and base_result is not None:
                return {**deepcopy(base_result), **family_cubes[mid].finish(), "id": mid}
            if joint is not None:
                return {"id":definition.id, "duration_joint_rows":joint.finish(),
                        "rowset_coverage":{"duration_joint_rows":"complete"}}
            totals = overall.result(r.basis)
            specs = {key: [{"key": value, "label": _axis_label(key, value), **tally.result(r.basis)}
                           for value, tally in sorted(counts.items(), key=lambda kv: _order(kv[0]))]
                     for key, counts in by_dimension.items()}
            base_result = {
                **(review.finish() if review is not None else {}),
                **(distribution.finish() if distribution is not None else {}),
                "id": definition.id, "duration_totals": totals, "duration_rules": {
                    "start_field": r.start, "end_field": r.end, "status_field": r.status,
                    "status_values": sorted(r.accepted), "month_field": r.month, "flag_field": r.flag,
                    "region_field": r.region, "category_field": r.category,
                    "target_month": None if definition.params.get("scope") == "all" else _month(
                        context.get("target_month") or (context.get("data_profile") or {}).get("target_month")
                    ),
                    "limit_hours": r.hours, "denominator": r.basis, "timezone": r.offset, "slot_hours": r.slot_hours,
                    "scope": "all" if definition.params.get("scope") == "all" else "configured",
                },
                "exclusion_rows": reasons(exclusions), "time_quality_rows": reasons(quality),
                "month_rows": specs["month"], "region_rows": specs["region"], "category_rows": specs["category"],
                "weekday_rows": specs["weekday"], "day_type_rows": specs["day_type"], "slot_rows": specs["slot"],
                "flag_rows": specs["flag"],
                "cross_rows": [{"month": key[0], "region": key[1], "category": key[2], "weekday": key[3], "slot": key[4],
                                "weekday_label": _axis_label("weekday", key[3]), **row.result(r.basis)}
                               for key, row in sorted(crossings.items(), key=lambda item: tuple(map(_order, item[0])))],
            }
            if family:
                return {**deepcopy(base_result), **family_cubes[mid].finish(), "id": mid}
            return {**base_result, **(cube.finish() if cube is not None else {})}

        if family:
            return consume_family, finish
        shared = SharedPage((self.module, r.start, r.end, r.offset, "local" if local_snapshot else "external"),
                            lambda page: list(map(parse, page)), consume)
        return RecordCollector(consume, finish, shared_page=shared)
