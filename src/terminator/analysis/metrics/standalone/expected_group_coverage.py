"""Read observed facts and explicit reporting coverage on the same scoped snapshot."""
from __future__ import annotations

from collections import Counter
from dataclasses import dataclass

from terminator.analysis.metrics.standalone.contributions import decimal, docs, numeric
from terminator.analysis.portable import AnalysisSpec, Condition, Dimension, Measure


STATES = {
    "recorded": "已开办且已报",
    "zero": "已开办且已报，真实零",
    "missing_report": "已开办、缺报",
    "unopened": "未开办",
    "unlisted": "缺期望回执",
    "unknown": "状态未知或声明量未填",
    "conflict": "回执重复或数据矛盾",
    "unkeyed": "分组键缺失",
}
KEYS = ("key1", "key2", "key3", "key4")
COUNTS = ("groups", "confirmed_groups", "recorded_groups", "zero_groups", "missing_report_groups",
          "unopened_groups", "unlisted_groups", "unknown_groups", "conflict_groups", "unkeyed_groups")
MEASURES = ("observed", "receipts", "opened", "unopened", "reported", "missing_report")


def text(value, key, limit=255):
    if not isinstance(value, str) or not value or len(value) > limit or value.strip() != value or not value.isprintable():
        raise ValueError(f"{key} 必须是非空文本")
    return value


@dataclass(frozen=True)
class Rules:
    keys: tuple[str, ...]
    kind: str
    fact_kind: str
    receipt_kind: str
    operating: str
    reporting: str
    open_values: tuple[str, ...]
    unopened_value: str
    reported_value: str
    missing_value: str
    quantity: str | None

    @classmethod
    def parse(cls, params):
        keys = params.get("coverage_keys")
        opens = params.get("coverage_open_values")
        if not isinstance(keys, list) or not 1 <= len(keys) <= 4:
            raise ValueError("期望覆盖请配置 1–4 个联合分组字段")
        if not isinstance(opens, list) or not 1 <= len(opens) <= 16:
            raise ValueError("请配置代表已开办的状态值")
        keys = tuple(text(k, "联合分组字段") for k in keys)
        opens = tuple(text(v, "已开办状态", 120) for v in opens)
        if len(set(keys)) != len(keys) or len(set(opens)) != len(opens):
            raise ValueError("联合分组字段和已开办状态值不能重复")
        fields = [text(params.get(key), key) for key in (
            "coverage_kind_field", "coverage_operating_field", "coverage_reporting_field",
        )]
        fact, receipt, unopened, reported, missing = (text(params.get(key), key, 120) for key in (
            "coverage_fact_value", "coverage_receipt_value", "coverage_unopened_value",
            "coverage_reported_value", "coverage_missing_value",
        ))
        if fact == receipt or unopened in opens or reported == missing:
            raise ValueError("事项与回执、已开办与未开办、已报与缺报的状态不能相同")
        quantity = params.get("coverage_reported_count_field")
        return cls(keys, fields[0], fact, receipt, fields[1], fields[2], opens, unopened, reported, missing,
                   text(quantity, "回执声明量字段") if quantity is not None else None)

    def analysis(self):
        def eq(field, value):
            return Condition(field=field, op="eq", value=value)

        fact, receipt = eq(self.kind, self.fact_kind), eq(self.kind, self.receipt_kind)
        dimensions = [Dimension(key=k, field=field) for k, field in zip(KEYS, self.keys)]
        checks = [
            [fact], [receipt],
            [receipt, Condition(field=self.operating, op="in", value=list(self.open_values))],
            [receipt, eq(self.operating, self.unopened_value)],
            [receipt, eq(self.reporting, self.reported_value)],
            [receipt, eq(self.reporting, self.missing_value)],
        ]
        measures = [Measure(key=key, op="count", where=where) for key, where in zip(MEASURES, checks, strict=True)]
        if self.quantity:
            measures.append(Measure(key="declared", op="sum", field=self.quantity, where=[receipt]))
        return AnalysisSpec(dimensions=dimensions, measures=measures, filters=[
            Condition(field=self.kind, op="in", value=[self.fact_kind, self.receipt_kind]),
        ])


def classify(row, rules, declared):
    if any(row[k] is None or isinstance(row[k], str) and not row[k].strip() for k in KEYS[:len(rules.keys)]):
        return "unkeyed"
    if row["receipts"] == 0:
        return "unlisted"
    if row["receipts"] != 1:
        return "conflict"
    if row["unopened"]:
        return "conflict" if row["observed"] or row["reported"] or declared not in (None, 0) else "unopened"
    if not row["opened"]:
        return "unknown"
    if row["reported"]:
        if rules.quantity:
            if declared is None:
                return "unknown"
            if declared != row["observed"]:
                return "conflict"
        return "recorded" if row["observed"] else "zero"
    return "missing_report" if row["missing_report"] else "unknown"


class Module:
    module = "expected_group_coverage"
    DESCRIPTION = "用授权同一批事项与开办／报送回执补齐已报真零，不伪造缺报或未知零值"
    EXACT_RESULT_VALUES = True
    PARAM_SCHEMA = {
        "coverage_keys": docs("array", "期望范围的 1–4 个联合分组字段（如账期、地区、类别）", True, itemType="string"),
        "coverage_kind_field": docs("string", "区分事项行与期望回执行的文本字段", True, fieldType="not_datetime"),
        "coverage_fact_value": docs("string", "代表事项行的值", True),
        "coverage_receipt_value": docs("string", "代表期望回执行的值", True),
        "coverage_operating_field": docs("string", "期望回执的开办状态文本字段", True, fieldType="not_datetime"),
        "coverage_open_values": docs("array", "代表已开办的值", True, itemType="string"),
        "coverage_unopened_value": docs("string", "代表未开办的值", True),
        "coverage_reporting_field": docs("string", "期望回执的报送状态文本字段", True, fieldType="not_datetime"),
        "coverage_reported_value": docs("string", "代表已报的值", True),
        "coverage_missing_value": docs("string", "代表缺报的值", True),
        "coverage_reported_count_field": docs("string", "可选：同口径回执声明量，不符时不确认", fieldType="numeric"),
    }
    PARAM_KEYS = tuple(PARAM_SCHEMA)

    def build_analysis(self, definition):
        if definition.inputs:
            raise ValueError("期望报送覆盖只使用当前方案同一授权范围，不绑定外部指标")
        return Rules.parse(definition.params).analysis()

    def build_query(self, definition, context):
        return None  # Only the scoped portable plan may read records.

    def normalize(self, definition, response, context):
        rules = Rules.parse(definition.params)
        items = response.get("items")
        if (response.get("complete") is not True or response.get("approximate") is not False
                or not isinstance(items, list) or response.get("groups") != len(items)):
            raise ValueError("期望报送覆盖需要完整分组，截断或取数失败不补零")
        rows, counts = [], Counter()
        subtotal = 0
        for item in items:
            declared = decimal(item.get("declared"))
            state = classify(item, rules, declared)
            counts[state] += 1
            amount = item["observed"] if state in {"recorded", "zero"} else None
            observed = item["observed"] if amount is not None or item["observed"] else None
            if amount is not None:
                subtotal += amount
            rows.append({
                **{key: item.get(key) for key in KEYS},
                "observed_count": observed, "confirmed_count": amount, "receipt_rows": item["receipts"],
                "declared_count": numeric(declared) if item["receipts"] == 1 else None,
                "state": state, "state_label": STATES[state],
            })
        confirmed = counts["recorded"] + counts["zero"]
        summary = {
            "groups": len(rows), "confirmed_groups": confirmed,
            **{state + "_groups": counts[state] for state in STATES},
            "confirmed_subtotal": subtotal if confirmed else None,
            "confirmed_total": subtotal if rows and confirmed == len(rows) else None,
            "source_version": response.get("version"),
        }
        return {"id": definition.id, "rows": rows, "summaryRows": [summary]}
