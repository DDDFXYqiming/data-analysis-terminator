from __future__ import annotations

import re
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
from typing import Annotated, Any, Literal, get_args

from pydantic import BaseModel, ConfigDict, Field, StrictBool, StrictFloat, StrictInt, StrictStr, model_validator

Offset = Annotated[str, Field(pattern=r"^(?:UTC|[+-](?:(?:0\d|1[0-3]):[0-5]\d|14:00))$")]
Key = Annotated[str, Field(pattern=r"^[A-Za-z][A-Za-z_0-9]{0,62}$")]
Name = Annotated[str, Field(min_length=1, max_length=255)]
Value = StrictStr | StrictFloat | StrictInt | StrictBool
NUMERIC = {"number", "float", "integer"}
DATES = {"date", "datetime"}
TEXT = {"string", "keyword"}
LITERAL_WHERE = frozenset({"contains", "not_contains"})
MEASURE_ONLY = LITERAL_WHERE | {"not_in"}


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, allow_inf_nan=False)


class Dimension(StrictModel):
    key: Key
    field: Name
    label: Name | None = None
    grain: Literal["day", "week", "month", "quarter", "year", "instant"] | None = None


def condition_value(op: str) -> str:
    if op in {"is_null", "not_null"}:
        return "forbidden"
    return "list" if op in {"in", "not_in"} else "scalar"


class Condition(StrictModel):
    field: Name
    op: Literal["eq", "ne", "in", "gt", "gte", "lt", "lte", "is_null", "not_null", "contains", "not_contains", "not_in"]
    value: Value | list[Value] | None = None

    @model_validator(mode="after")
    def check_value(self) -> Condition:
        form = condition_value(self.op)
        if form == "list":
            if not isinstance(self.value, list) or not 1 <= len(self.value) <= 500:
                raise ValueError("in 需要 1 至 500 个值")
        elif form == "forbidden":
            if self.value is not None:
                raise ValueError("空值判断不接受额外参数")
        elif self.op in LITERAL_WHERE:
            if (not isinstance(self.value, str) or not self.value.strip()
                    or len(self.value) > 120 or not self.value.isprintable()):
                raise ValueError("字面匹配需要 1–120 个普通文本字符")
        elif self.value is None or isinstance(self.value, list):
            raise ValueError(f"{self.op} 需要单个非空值")
        return self


KEY_OPS = {"key_count", "key_missing", "key_distinct", "duplicate_groups", "extra_rows", "duplicate_rows",
           "extra_pct", "duplicate_pct"}
WEIGHT_OPS = {"weighted_avg", "weighted_sum", "weight_total", "pair_missing"}
PRESENCE_OPS = {"present", "missing", "valid_pct"}
INTEGER_OPS = {"count", "distinct", "present", "missing", "pair_missing"} | (KEY_OPS - {"extra_pct", "duplicate_pct"})
BASE_OPS = {"count", "distinct", "avg", "sum"}


def measure_rule(op: str) -> dict:
    field = "forbidden" if op in KEY_OPS else "optional" if op == "count" else "required"
    numeric = op not in KEY_OPS | PRESENCE_OPS | {"count", "distinct"}
    return {
        "field": field,
        "fieldTypes": sorted(NUMERIC if numeric else NUMERIC | DATES | TEXT | {"boolean"}) if field != "forbidden" else [],
        "keysRequired": op in KEY_OPS,
        "weightRequired": op in WEIGHT_OPS,
        "percentileRequired": op == "percentile",
        "defaultPrecision": 0 if op in INTEGER_OPS else Measure.model_fields["precision"].default,
    }


class Measure(StrictModel):
    key: Key
    label: Name | None = None
    op: Literal[
        "count", "sum", "avg", "distinct", "min", "max", "present", "missing", "valid_pct",
        "key_count", "key_missing", "key_distinct", "duplicate_groups", "extra_rows", "duplicate_rows",
        "extra_pct", "duplicate_pct", "percentile", "var_pop", "var_samp", "stddev_pop", "stddev_samp",
        "weighted_sum", "weight_total", "weighted_avg", "pair_missing",
    ]
    field: Name | None = None
    keys: list[Name] | None = Field(default=None, min_length=1, max_length=6)
    weight: Name | None = None
    percentile: float | None = Field(default=None, ge=0, le=100)
    where: list[Condition] | None = Field(default=None, min_length=1, max_length=16)
    precision: int = Field(default=2, ge=0, le=10)
    unit: str = Field(default="", max_length=40)

    @model_validator(mode="after")
    def check_op(self) -> Measure:
        rule = measure_rule(self.op)
        if rule["keysRequired"]:
            if not self.keys or len(set(self.keys)) != len(self.keys) or self.field:
                raise ValueError("业务键统计需要不重复的 keys，不接受 field")
        elif self.keys or (rule["field"] == "required" and not self.field):
            raise ValueError(f"度量 {self.key} 的 {self.op} 需要指定 field，不接受 keys")
        if rule["weightRequired"] != bool(self.weight):
            raise ValueError("仅加权运算必须指定 weight")
        if rule["percentileRequired"] != (self.percentile is not None):
            raise ValueError("仅分位数必须指定百分位 percentile（0–100）")
        if rule["defaultPrecision"] == 0:
            if "precision" in self.model_fields_set and self.precision != 0:
                raise ValueError("计数和去重只能使用整数精度")
            self.precision = 0
        return self


def measure_catalog() -> dict:
    return {
        "operations": {op: measure_rule(op) for op in get_args(Measure.model_fields["op"].annotation)},
        "where": {op: condition_value(op) for op in get_args(Condition.model_fields["op"].annotation)},
        "weightTypes": sorted(NUMERIC),
    }


class Period(StrictModel):
    field: Name
    start: str | None = None
    end: str | None = None

    @model_validator(mode="after")
    def bounds(self) -> Period:
        if not (self.start or self.end):
            raise ValueError("统计区间至少给出一个边界")
        for item in (self.start, self.end):
            if item is not None:
                instant(item)
        return self


class Sort(StrictModel):
    key: Key
    order: Literal["asc", "desc"] = "asc"


class AnalysisSpec(StrictModel):
    dataset: Literal["current"] = "current"
    timezone: Offset | None = None
    dimensions: list[Dimension] = Field(default_factory=list, max_length=6)
    measures: list[Measure] = Field(min_length=1, max_length=24)
    filters: list[Condition] = Field(default_factory=list, max_length=32)
    period: Period | None = None
    sort: list[Sort] = Field(default_factory=list, max_length=12)
    limit: int | None = Field(default=None, ge=1, le=100_000)
    full_group_totals: bool | None = None

    @model_validator(mode="after")
    def validate_keys(self) -> AnalysisSpec:
        self.check_filter_scope()
        keys = [x.key for x in [*self.dimensions, *self.measures]]
        order = [x.key for x in self.sort]
        if len(set(keys)) != len(keys):
            raise ValueError("维度和度量的输出键不能重复")
        if len(set(order)) != len(order) or not set(order) <= set(keys):
            raise ValueError("排序只能引用不重复的输出键")
        return self

    def fields(self) -> set[str]:
        names = {item.field for item in [*self.dimensions, *self.measures, *self.filters] if item.field}
        for m in self.measures:
            names.update(m.keys or [])
            names.update(c.field for c in m.where or [])
            if m.weight:
                names.add(m.weight)
        if self.period:
            names.add(self.period.field)
        return names

    def check_filter_scope(self) -> None:
        if any(condition.op in MEASURE_ONLY for condition in self.filters):
            raise ValueError("该条件只用于度量，不能作为取数范围或授权筛选")

    def check_fields(self, types: dict[str, str]) -> None:
        # bind() also checks row authorization using a copied spec.
        self.check_filter_scope()
        for name in sorted(self.fields()):
            kind = types.get(name)
            if not kind:
                raise ValueError(f"字段「{name}」不在当前数据集中")
            if kind not in NUMERIC | DATES | TEXT | {"boolean"}:
                raise ValueError(f"字段「{name}」类型 {kind} 暂不支持通用分析")
        for d in self.dimensions:
            if d.grain == "instant" and types[d.field] != "datetime":
                raise ValueError(f"事件时间「{d.field}」需要带时分秒的日期时间，纯日期无法判断顺序")
            if (types[d.field] in DATES) != bool(d.grain):
                raise ValueError(f"只有日期字段可按时间分桶，日期维度「{d.field}」必须指定 grain")
        for i, m in enumerate(self.measures):
            path = f"measures[{i}]（{m.key}）"
            if m.weight and types[m.weight] not in NUMERIC:
                raise ValueError(f"{path}.weight 权重需要数值字段，不能使用「{m.weight}」")
            if m.field and types[m.field] not in measure_rule(m.op)["fieldTypes"]:
                raise ValueError(f"{path}.field {m.op} 需要数值字段，不能使用「{m.field}」")
        if self.period and types[self.period.field] not in DATES:
            raise ValueError("统计区间需要日期字段")
        for f in [*self.filters, *(c for m in self.measures for c in m.where or [])]:
            if f.op in LITERAL_WHERE and types[f.field] not in TEXT:
                raise ValueError("字面匹配需要已声明的单值精确文本字段")
            if f.op in {"gt", "gte", "lt", "lte"} and types[f.field] not in NUMERIC | DATES:
                raise ValueError("范围比较只支持数值和日期")
            if f.value is not None:
                for v in f.value if isinstance(f.value, list) else [f.value]:
                    literal(v, types[f.field])


def offset_minutes(offset: str) -> int:
    if offset == "UTC":
        return 0
    if not re.fullmatch(r"[+-](?:(?:0\d|1[0-3]):[0-5]\d|14:00)", offset):
        raise ValueError("时区只支持 UTC 或固定偏移，例如 +08:00")
    return (int(offset[1:3]) * 60 + int(offset[4:])) * (-1 if offset[0] == "-" else 1)


def input_datetime(value: str) -> str:
    match = re.fullmatch(
        r"(\d{4})(?P<sep>[-/.])(\d{1,2})(?P=sep)(\d{1,2})(?:[ T](\d{1,2}):(\d{2})(?::(\d{2}))?)?", value
    )
    if not match:
        return value
    year, _, month, day, hour, minute, second = match.groups()
    dt = datetime(int(year), int(month), int(day), int(hour or 0), int(minute or 0), int(second or 0))
    return dt.isoformat() if hour else dt.date().isoformat()


def instant(value: str, offset: str = "UTC") -> datetime:
    if not isinstance(value, str) or not re.fullmatch(
        r"\d{4}-\d\d-\d\d(?:[ T]\d\d:\d\d(?::\d\d(?:\.\d{1,6})?)?(?:Z|[+-]\d\d:\d\d)?)?", value
    ):
        raise ValueError("日期请用 YYYY-MM-DD 或带时间的 ISO 8601 格式")
    if zone := re.search(r"[+-]\\d\\d:\\d\\d$", value):
        offset_minutes(zone.group())
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if parsed.microsecond % 1000:
        raise ValueError("通用日期最多支持毫秒精度")
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone(timedelta(minutes=offset_minutes(offset))))
    return parsed.astimezone(timezone.utc).replace(tzinfo=None)


def literal(value: Any, kind: str, offset: str = "UTC") -> Any:
    if kind in DATES:
        dt = instant(value, offset if kind == "datetime" else "UTC")
        if kind == "date":
            if dt.time() != datetime.min.time():
                raise ValueError("纯日期字段不能指定非零时分秒")
            return dt.date()
        return dt
    if kind == "integer" and type(value) is int:
        if not -(2**63) <= value < 2**63:
            raise ValueError("整数过滤值超出支持范围")
        return value
    if kind in {"number", "float"} and type(value) in (int, float):
        number = decimal_value(value)
        if Decimal(str(float(number))) != number:
            raise ValueError("数值过滤条件超出两端可共同表示的精度")
        return number
    if kind == "boolean" and type(value) is bool:
        return value
    if kind in TEXT and isinstance(value, str):
        return value
    raise ValueError(f"过滤值与字段类型 {kind} 不符")


def decimal_value(value: Any) -> Decimal:
    try:
        number = Decimal(str(value))
    except (InvalidOperation, ValueError) as exc:
        raise ValueError("无法读取数值") from exc
    if not number.is_finite() or number.as_tuple().exponent < -12 or number.copy_abs() >= Decimal("1e26"):
        raise ValueError("数值超出通用分析支持的范围（最多 26 位整数、12 位小数）")
    return number if number else Decimal(0)


def bucket_name(value: date | datetime, grain: str) -> str:
    if grain == "instant":
        if not isinstance(value, datetime):
            raise ValueError("事件流需要带时分秒的日期时间")
        return value.isoformat(timespec="milliseconds") + "Z"
    if grain == "year":
        return f"{value.year:04d}"
    if grain == "quarter":
        return f"{value.year:04d}-Q{(value.month - 1) // 3 + 1}"
    if grain == "month":
        return f"{value.year:04d}-{value.month:02d}"
    return value.isoformat()[:10]
