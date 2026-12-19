"""Group once before joining exact personnel denominators from a versioned dictionary."""
from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass
from decimal import Decimal

from terminator.analysis.metrics.standalone.contributions import docs, numeric
from terminator.analysis.portable import AnalysisSpec, Condition, Measure
from terminator.analysis.portable.query import bind
from terminator.data.link_sources import check_columns, key_label, key_of, keys, snapshot_rows, type_family

PARAMS = {
    "lookup_population_field": docs("string", "辅助字典每组唯一的人员数量列"),
    "lookup_population_label_field": docs("string", "可选：辅助字典的标准名称、版本说明或归类列"),
    "lookup_auxiliary_version": docs("integer", "固定已保留的字典版本；不填就用当前版本"),
    "lookup_population_per": docs("integer", "每多少人员的事项数，默认每百人"),
    "lookup_population_filters": docs("array", "分子共同筛选，例如只计事项行"),
}
SUMMARY_COUNTS = ("mainRows", "unkeyedRows", "groups", "comparableGroups", "unmatchedGroups",
                  "invalidGroups", "emptyGroups", "zeroGroups", "ambiguousGroups")
_LABELS = {
    "ok": "已核对", "unmatched": "未匹配辅助记录", "empty": "分母未填", "invalid": "分母不是有效人数",
    "zero": "人员零值，不能计算比值", "ambiguous": "辅助键重复", "missing_source": "辅助字典未接入",
    "version_unavailable": "所选辅助字典版本不可用",
}
_PEOPLE = re.compile(r"[0-9]{1,12}\Z", re.ASCII)


@dataclass(frozen=True)
class Setup:
    left: list[str]
    right: list[str]
    people: str
    label: str | None
    pin: int | None
    per: int
    filters: list[Condition]
    limit: int


def configured(params: dict) -> bool:
    return bool(params.keys() & PARAMS.keys())


def _field(value) -> bool:
    return isinstance(value, str) and 1 <= len(value) <= 255 and value.strip() == value


def configuration(params: dict) -> Setup:
    left = keys(params.get("lookup_left_keys"))
    right = keys(params.get("lookup_right_keys"))
    if len(left) != len(right):
        raise ValueError("人员分母的主表和辅助字典联合键必须按相同顺序配对")
    people = params.get("lookup_population_field")
    label = params.get("lookup_population_label_field")
    if not _field(people) or (label is not None and not _field(label)) or people in right or people == label:
        raise ValueError("选择人数列，人数列不能与辅助键或标准名称列相同")
    pin = params.get("lookup_auxiliary_version")
    if pin is not None and (type(pin) is not int or not 1 <= pin <= 2**31 - 1):
        raise ValueError("固定字典版本必须为明确的正整数")
    per = params.get("lookup_population_per", 100)
    limit = params.get("lookup_limit", 200)
    if type(per) is not int or not 1 <= per <= 1_000_000 or type(limit) is not int or not 1 <= limit <= 1000:
        raise ValueError("报告单位须为 1–1000000 人，展示上限须为 1–1000 行")
    filters = params.get("lookup_population_filters", [])
    if not isinstance(filters, list) or len(filters) > 32:
        raise ValueError("分子筛选条件最多 32 项")
    if params.get("lookup_mode", "left") != "left" or any(
        params.get(k) not in (None, "") for k in ("lookup_amount_field", "lookup_group_column",
                                                "lookup_filter_column", "lookup_filter_value")
    ):
        raise ValueError("人员比率保留所有观测组，不能同时使用逐行关联的筛选、分组、金额或内关联")
    return Setup(left, right, people, label, pin, per, [Condition.model_validate(c) for c in filters], limit)


def _count_value(raw) -> tuple[str, int | None]:
    if raw is None or isinstance(raw, str) and not raw.strip():
        return "empty", None
    value = raw.strip() if isinstance(raw, str) else ""
    if not _PEOPLE.fullmatch(value):
        return "invalid", None
    people = int(value)
    return ("ok" if people else "zero"), people


def _query(setup: Setup, context: dict):
    data = context["data_profile"]
    if any(c.get("field") not in setup.left for c in data.get("row_filters") or []):
        raise ValueError("存在未纳入联合键的授权筛选，不能为该子范围引用整组人员人数")
    return bind(AnalysisSpec(measures=[Measure(key="records", op="count")], filters=setup.filters), context)


def _row(key, n, evidence, config: Setup):
    state, denominator = ("unmatched", None) if evidence is None else (evidence[0], evidence[1])
    value = numeric(Decimal(n) * config.per / denominator) if state == "ok" else None
    return {"group": key_label(key), **{f"key{i+1}": v for i, v in enumerate(key)},
            "numerator": n, "denominator": denominator, "per": config.per, "rate": value, "state": state,
            "stateLabel": _LABELS[state], "auxiliaryLabel": evidence[2] if evidence else None}


def normalize(setup: Setup, primary, auxiliary, context: dict, *, missing: str = "missing_source") -> dict:
    out = dict(scopeSeries=True, linkSeries=True, per=setup.per, mainVersion=primary.version if primary else None,
               auxVersion=auxiliary.version if auxiliary else None, requestedAuxVersion=setup.pin, rateRows=[])
    if primary is None or auxiliary is None:
        state = missing if primary else "missing_source"
        scope = "主数据尚无有效版本" if not primary else _LABELS[state]
        return dict(out, scope=scope, status=state, summaryRows=[])
    query = _query(setup, context)
    right_fields = list(dict.fromkeys([*setup.right, setup.people, *([setup.label] if setup.label else [])]))
    check_columns(primary, setup.left)
    check_columns(auxiliary, right_fields)
    for left, right in zip(setup.left, setup.right, strict=True):
        if (left not in query.types or type_family(query.types[left]) != "text"
                or type_family(primary.schema[left]) != "text" or type_family(auxiliary.schema[right]) != "text"):
            raise ValueError("人员分母两侧的匹配键须为已声明的文本，保留编号前导零")
    groups = Counter()
    excluded = 0
    for _, row in snapshot_rows(primary, setup.left, query):
        key = key_of(row, setup.left)
        if key is None:
            excluded += 1
        else:
            groups[key] += 1
    evidence = {}
    if groups:
        for _, row in snapshot_rows(auxiliary, right_fields):
            key = key_of(row, setup.right)
            if key not in groups:
                continue
            if key in evidence:
                evidence[key] = ("ambiguous", None, None)
                continue
            state, amount = _count_value(row[setup.people])
            evidence[key] = state, amount, row.get(setup.label) if setup.label else None
    report = [_row(key, groups[key], evidence.get(key), setup) for key in sorted(groups)]
    statuses = Counter(r["state"] for r in report)
    summary = dict(mainVersion=primary.version, auxVersion=auxiliary.version, per=setup.per,
                   mainRows=sum(groups.values()) + excluded, unkeyedRows=excluded, groups=len(report),
                   comparableGroups=statuses["ok"], unmatchedGroups=statuses["unmatched"],
                   invalidGroups=statuses["invalid"], emptyGroups=statuses["empty"], zeroGroups=statuses["zero"],
                   ambiguousGroups=statuses["ambiguous"])
    scope = (f"主表 v{primary.version} · 辅助字典 v{auxiliary.version} · 每 {setup.per} 人事项量。"
             "分子只计当前授权及筛选范围内已录行；分母是每个联合键的人员数量，每组只计一次。"
             "字典独有组不推定零事项，不合并跨期人员分母。")
    status = "partial" if excluded or statuses["ok"] < len(report) else "ok" if groups else "empty"
    return {**out, **summary, "scope": scope, "status": status, "summaryRows": [summary],
            "rateRows": report[:setup.limit], "truncatedRowSets": ["rateRows"] if len(report) > setup.limit else []}
