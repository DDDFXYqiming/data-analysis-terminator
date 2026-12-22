"""Configurable action coverage over the existing exact portable aggregate."""
from __future__ import annotations

import re
from dataclasses import dataclass
from decimal import Decimal
from itertools import combinations

from pydantic import Field

from terminator.analysis.metrics.standalone.contributions import decimal, numeric, ratio
from terminator.analysis.portable import AnalysisSpec, Condition, Measure

PRIORITY = "governance_assignment"
BREAKDOWN = "governance_breakdown"
IDENTITY = "governance_identity_mode"
BUCKETS = "coverageRows"
DETAIL_COUNTS = ("whole_groups", "whole_members", "window_groups", "window_members",
                 "coverage_denominator", "eligible_whole", "eligible_window")
DETAIL_SUMMARY = ("known_selector_rows", "unknown_selector_rows", "unassigned")
OTHER = "_other"
PRIORITY_COUNTS = ("assigned", "assigned_window_members", "awaiting_evidence")
PARAMS = {
    PRIORITY: {"type": "enum", "options": ["independent", "first"], "desc": "保留独立候选或按优先级首条分流"},
    "governance_actions": {"type": "array", "desc": "定义 1–3 个动作，按布尔列或单个条件选入，配置情景比例和核实说明"},
    BREAKDOWN: {"type": "boolean", "desc": "公开完整覆盖分母、双窗口重复分组与其余桶"},
    IDENTITY: {"type": "enum", "options": ["unique", "physical"],
               "desc": "唯一事实行身份（默认）或只计物理行（没有对象归属或回执保证）"},
    "governance_record_field": {"type": "string", "fieldType": "not_datetime", "desc": "唯一、非空的事实行标识"},
    "governance_repeat_fields": {"type": "array", "itemType": "string", "desc": "精确重复分组键（1–5 列）"},
    "governance_window_field": {"type": "string", "fieldType": "not_datetime", "desc": "每行的账期键"},
    "governance_receipt_action_field": {"type": "string", "fieldType": "not_datetime", "desc": "可选：回执归属的动作键"},
    "governance_receipt_amount_field": {"type": "string", "fieldType": "numeric", "desc": "可选：已核实回执量"},
    "governance_filters": {"type": "array", "desc": "共同数据范围，例如仅计流水，不计报送状态行"},
}
ACTION_COUNTS = ("covered", "exclusive", "shared", "whole_extra", "window_extra",
                 "excluded_whole_keys", "excluded_window_keys")
SUMMARY_COUNTS = ("total", "union_covered", "overlap_rows")
_KEY = re.compile(r"[a-z][a-z0-9_-]{0,31}", re.ASCII)
_TEXT = ("label", "evidence", "hypothesis", "verification", "next_metric")


def configured(params: dict) -> bool:
    return bool(PARAMS.keys() & params.keys())


def _name(v) -> bool:
    return isinstance(v, str) and 1 <= len(v) <= 255 and v == v.strip()


@dataclass(frozen=True)
class Action:
    key: str
    selector: Condition
    fraction: Decimal
    text: dict[str, str]
    priority: int
    basis: str


@dataclass(frozen=True)
class Config:
    actions: list[Action]
    identity: str | None
    repeat: list[str]
    window: str
    receipt_action: str | None
    receipt_amount: str | None
    filters: list[Condition]
    first: bool
    breakdown: bool


def configuration(params: dict) -> Config:
    if "rows" in params:
        raise ValueError("动作计算与旧版动作文案模板不可混用")
    src = params.get("governance_actions")
    if not isinstance(src, list) or not 1 <= len(src) <= 3:
        raise ValueError("配置 1–3 个动作，或继续使用原动作模板")
    breakdown = params.get(BREAKDOWN, False)
    if type(breakdown) is not bool:
        raise ValueError("窗口分组核对需要明确布尔开关")
    actions = []
    for i, raw in enumerate(src, 1):
        if not isinstance(raw, dict) or set(raw) - {"key", "field", "condition", "fraction", "priority", "basis", *_TEXT}:
            raise ValueError("动作只接受键、选入条件、比例、优先级和核实说明")
        key = raw.get("key")
        if ("field" in raw) == ("condition" in raw):
            raise ValueError("每个动作请二选一：布尔字段或单个选入条件")
        if "field" in raw:
            if not _name(raw["field"]):
                raise ValueError("请选择已声明的布尔字段")
            selector = Condition(field=raw["field"], op="eq", value=True)
        else:
            selector = Condition.model_validate(raw["condition"])
            if selector.op not in {"eq", "in", "contains"} or not _name(selector.field):
                raise ValueError("动作选入仅支持单值等于、集合或字面包含")
        if selector.op == "in" and any(type(v) is not type(selector.value[0]) for v in selector.value):
            raise ValueError("动作的集合须使用同一类型")
        basis = raw.get("basis", "window")
        if basis not in ("whole", "window"):
            raise ValueError("情景基数请选择全期留一或账期内留一")
        fraction = decimal(raw.get("fraction"))
        priority = raw.get("priority", i)
        if (not isinstance(key, str) or not _KEY.fullmatch(key)
                or fraction is None or not 0 <= fraction <= 1 or type(priority) is not int or not 1 <= priority <= 99):
            raise ValueError("动作需要有效键、0–1 比例及 1–99 优先级")
        text = {name: raw.get(name, key if name == "label" else "") for name in _TEXT}
        if any(not isinstance(v, str) or len(v) > 240 for v in text.values()) or not text["label"].strip():
            raise ValueError("动作名称非空，说明最多 240 字")
        if any(a.key == key or a.selector == selector for a in actions):
            raise ValueError("动作键和选入条件不能重复")
        actions.append(Action(key, selector, fraction, text, priority, basis))
    identity = params.get("governance_record_field")
    window = params.get("governance_window_field")
    repeat = params.get("governance_repeat_fields")
    mode = params.get(IDENTITY, "unique")
    if mode not in ("unique", "physical") or mode == "physical" and (
        not breakdown or "governance_record_field" in params or any(
            name in params for name in ("governance_receipt_action_field", "governance_receipt_amount_field")
        )
    ):
        raise ValueError("仅按物理行须开启窗口分组，不能声称有源行身份或回执归属")
    if (mode == "unique" and not _name(identity) or not _name(window) or not isinstance(repeat, list)
            or not 1 <= len(repeat) <= 5 or any(not _name(v) for v in repeat)
            or len({*repeat, window}) != len(repeat) + 1 or identity in {*repeat, window}):
        raise ValueError("行标识、账期列和 1–5 个重复键须为不同的源字段")
    receipt_action = params.get("governance_receipt_action_field")
    amount = params.get("governance_receipt_amount_field")
    if (receipt_action is None) != (amount is None) or (
        receipt_action is not None and (not _name(receipt_action) or not _name(amount) or receipt_action == amount)
    ):
        raise ValueError("回执动作与实际量必须同时配置不同列")
    filters = params.get("governance_filters", [])
    if not isinstance(filters, list) or len(filters) > 32:
        raise ValueError("动作的共同统计范围最多 32 项")
    assignment = params.get(PRIORITY, "independent")
    if assignment not in ("independent", "first"):
        raise ValueError("动作分配请选择独立核对或按优先级首条")
    if assignment == "first" and amount and len(actions) > 2:
        raise ValueError("三动作首条分流请单独绑定版本化外部回执，不在同一事实度量中读取回执列")
    return Config(actions, identity, repeat, window, receipt_action, amount,
                  [Condition.model_validate(c) for c in filters], assignment == "first", breakdown)


def _membership(config: Config, idxs: tuple[int, ...]) -> list[Condition]:
    return [config.actions[i].selector for i in idxs]


def _excluded(action):
    rule = action.selector
    op = {"eq": "ne", "in": "not_in", "contains": "not_contains"}[rule.op]
    return Condition(field=rule.field, op=op, value=rule.value)


def _assigned(config, i):
    action = config.actions[i]
    earlier = (other for other in config.actions if (other.priority, other.key) < (action.priority, action.key))
    return [action.selector, *map(_excluded, earlier)]


def _overlap_key(idxs: tuple[int, ...]) -> str:
    return "joined_" + "_".join(map(str, idxs))


def _intersections(config: Config):
    for n in range(2, len(config.actions) + 1):
        yield from combinations(range(len(config.actions)), n)


class BreakdownAnalysis(AnalysisSpec):
    """Internal plan; a public aggregate still accepts at most 24 measures."""

    measures: list[Measure] = Field(min_length=1, max_length=36)


def _windows(config: Config, suffix: int | str, conditions, *, groups: bool) -> list[Measure]:
    result = []
    for prefix, keys in (("all", config.repeat), ("window", [*config.repeat, config.window])):
        result.append(Measure(key=f"{prefix}_extra_{suffix}", op="extra_rows", where=conditions, keys=keys))
        if groups:
            result.append(Measure(key=f"{prefix}_groups_{suffix}", op="duplicate_groups", where=conditions, keys=keys))
    return result


def analysis(config: Config) -> AnalysisSpec:
    metrics = [Measure(key="unique_records", op="key_distinct", keys=[config.identity])] if config.identity else []
    for i, action in enumerate(config.actions):
        conditions = _membership(config, (i,))
        metrics.append(Measure(key=f"covered_{i}", op="count", where=conditions))
        if config.first:
            conditions = _assigned(config, i)
            metrics.append(Measure(key=f"assigned_{i}", op="count", where=conditions))
            if not config.breakdown:
                metrics.append(Measure(key=f"window_members_{i}", op="duplicate_rows", where=conditions,
                                       keys=[*config.repeat, config.window]))
        metrics += _windows(config, i, conditions, groups=config.breakdown)
        if config.receipt_amount:
            conditions = [*conditions, Condition(field=config.receipt_action, op="eq", value=action.key)]
            metrics.append(Measure(key=f"receipt_amount_{i}", op="sum", field=config.receipt_amount, where=conditions))
    metrics += [Measure(key=_overlap_key(idxs), op="count", where=_membership(config, idxs))
                for idxs in _intersections(config)]
    if config.breakdown:
        remainder = [_excluded(action) for action in config.actions]
        metrics.append(Measure(key="remainder", op="count", where=remainder))
        metrics += _windows(config, "other", remainder, groups=True)
    if config.first or config.breakdown:
        metrics.append(Measure(key="known_flags", op="count",
                               where=[Condition(field=field, op="not_null")
                                      for field in dict.fromkeys(action.selector.field for action in config.actions)]))
    if config.receipt_amount:
        metrics += [
            Measure(key="supplied_receipts", op="present", field=config.receipt_amount),
            Measure(key="negative_receipts", op="count", where=[
                Condition(field=config.receipt_amount, op="lt", value=0),
            ]),
        ]
    return (BreakdownAnalysis if config.breakdown else AnalysisSpec)(measures=metrics, filters=config.filters)


def _sample(data, key) -> int:
    counts = (data.get("sampleCounts") or {}).get(key)
    if counts is None:
        return 0
    if not isinstance(counts, list) or len(counts) != 1 or type(counts[0]) is not int or counts[0] < 0:
        raise ValueError("动作的样本数无法核实")
    return counts[0]


def normalize(data: dict, config: Config) -> dict:
    items = data.get("items")
    if (data.get("complete") is not True or data.get("approximate") is not False
            or not isinstance(items, list) or len(items) != 1):
        raise ValueError("动作共同范围没有完整结果，不能估计覆盖或减少量")
    values = items[0]
    total = data["total"]
    if config.identity is not None and values["unique_records"] != total:
        raise ValueError("动作范围包含空行标识或重复行标识，不能核实覆盖")
    size = len(config.actions)
    covered = {(i,): values[f"covered_{i}"] for i in range(size)}
    covered.update({idxs: values[_overlap_key(idxs)] for idxs in _intersections(config)})
    union = sum((1 if len(idxs) % 2 else -1) * n for idxs, n in covered.items())
    shared = sum(
        ((-1) ** len(idxs)) * (len(idxs) - 1) * n for idxs, n in covered.items() if len(idxs) > 1
    )
    overlaps = [
        {"left": config.actions[l].key, "right": config.actions[r].key,
         "left_label": config.actions[l].text["label"], "right_label": config.actions[r].text["label"],
         "covered": covered[l, r]}
        for l, r in combinations(range(size), 2)
    ]
    complete_assignment = not (config.first or config.breakdown) or values["known_flags"] == total
    if config.first and complete_assignment and sum(values[f"assigned_{i}"] for i in range(size)) != union:
        raise ValueError("按首条分流的事实量与联合覆盖不一致")
    receipts = [_sample(data, f"receipt_amount_{i}") for i in range(size)] if config.receipt_amount else None
    verified = sum(receipts) if receipts is not None else None
    safe = (receipts is not None and complete_assignment and values["negative_receipts"] == 0
            and values["supplied_receipts"] == verified)
    receipt_state = ("未接入" if receipts is None else "需核对归属或回执值" if not safe
                     else "仅汇总有回执的事实行" if verified else "无回执")
    if config.breakdown and complete_assignment and values["remainder"] != total - union:
        raise ValueError("动作联合覆盖和其余桶未与完整分母闭合")
    rows = []
    for i, action in enumerate(config.actions):
        target = covered[i,]
        base = values[f"assigned_{i}"] if config.first else target
        exclusive = sum((1 if len(idxs) % 2 else -1) * n for idxs, n in covered.items() if i in idxs)
        whole, within = values[f"all_extra_{i}"], values[f"window_extra_{i}"]
        full_base, window_base = (_sample(data, f"{period}_extra_{i}") for period in ("all", "window"))
        if (not 0 <= exclusive <= target <= total or not 0 <= within <= whole <= target
                or not within <= window_base <= full_base <= base or whole > full_base):
            raise ValueError("动作覆盖或重复度量不一致")
        row = dict(key=action.key, priority=action.priority, **action.text, covered=target,
                   coverage_pct=ratio(Decimal(target), Decimal(total)), exclusive=exclusive,
                   shared=target - exclusive, whole_extra=whole,
                   window_extra=within, window_difference=whole - within if window_base == full_base else None,
                   excluded_whole_keys=base - full_base, excluded_window_keys=base - window_base,
                   scenario_pct=numeric(100 * action.fraction),
                   scenario_reduction=numeric((whole if action.basis == "whole" else within) * action.fraction),
                   receipt_count=receipts[i] if safe else None,
                   actual_reduction=numeric(decimal(values[f"receipt_amount_{i}"])) if safe and receipts[i] else None)
        if config.first:
            row.update(assigned=base if complete_assignment else None,
                       assigned_window_members=(within + values[f"window_groups_{i}"] if config.breakdown
                                                else values[f"window_members_{i}"]) if complete_assignment else None,
                       awaiting_evidence=base - receipts[i] if safe else base if complete_assignment else None,
                       assignment_state="first" if complete_assignment else "missing_flags")
            if not complete_assignment:
                for column in ("whole_extra", "window_extra", "window_difference", "excluded_whole_keys",
                               "excluded_window_keys", "scenario_reduction"):
                    row[column] = None
        if config.breakdown:
            row.update(_coverage(data, values, i, base, total, complete_assignment))
            row.update(assigned_pct=ratio(Decimal(base), Decimal(total)) if config.first and complete_assignment else None,
                       scenario_basis=action.basis)
            if not config.first:
                row.update(dict.fromkeys(PRIORITY_COUNTS))
            basis = row["whole_extra" if action.basis == "whole" else "window_extra"]
            row["scenario_reduction"] = numeric(basis * action.fraction) if basis is not None and config.identity else None
            if config.first:
                row["assigned_window_members"] = row["window_members"]
            if not complete_assignment:
                row["coverage_pct"] = None
        rows.append(row)
    if not 0 <= shared <= union <= total:
        raise ValueError("动作的联合覆盖和重叠量不一致")
    rows.sort(key=lambda r: (r["priority"], r["key"]))
    actual = sum((decimal(values[f"receipt_amount_{i}"]) for i in range(size) if safe and receipts[i]),
                 Decimal(0)) if safe and verified else None
    summary = dict(total=total, union_covered=union, coverage_pct=ratio(Decimal(union), Decimal(total)),
                   overlap_rows=shared, receipt_count=verified if safe else None,
                   actual_reduction=numeric(actual), receipt_state=receipt_state)
    output = {}
    if config.breakdown:
        assigned = values["remainder"] if complete_assignment else None
        other = {**dict.fromkeys(rows[0]), "key": OTHER, "label": "其余（均未命中）", "covered": assigned,
                 "assigned": assigned if config.first else None, "scenario_reduction": None,
                 "receipt_count": None, "actual_reduction": None,
                 "assigned_pct": ratio(Decimal(assigned), Decimal(total))
                 if assigned is not None and config.first else None,
                 **_coverage(data, values, "other", values["remainder"], total, complete_assignment)}
        summary.update(known_selector_rows=values["known_flags"], unknown_selector_rows=total - values["known_flags"],
                       unassigned=assigned, identity_mode="unique" if config.identity else "physical",
                       assignment_state=("first" if config.first else "independent") if complete_assignment else "missing_flags")
        if not complete_assignment:
            summary["coverage_pct"] = None
        output = {BUCKETS: [*rows, other],
                  "rowset_coverage": {BUCKETS: "complete" if complete_assignment else "limited"}}
    return dict(rows=rows, row_count=len(rows), overlapRows=overlaps, summaryRows=[summary], status="ok",
                complete=True, **summary, **output)


def _coverage(data, values, suffix, base, total, known):
    row = {"coverage_denominator": total}
    for scope, prefix in (("whole", "all"), ("window", "window")):
        valid = _sample(data, f"{prefix}_extra_{suffix}")
        groups = values[f"{prefix}_groups_{suffix}"]
        extra = values[f"{prefix}_extra_{suffix}"]
        if not 0 <= groups <= extra or not groups + extra <= valid <= base:
            raise ValueError("组数、涉及行和留一余量不一致")
        resolved = known and valid == base
        row.update({f"{scope}_groups": groups if resolved else None, f"{scope}_members": groups + extra if resolved else None,
                    f"{scope}_extra": extra if resolved else None, f"eligible_{scope}": valid if known else None,
                    f"excluded_{scope}_keys": base - valid if known else None})
    row["window_difference"] = (row["whole_extra"] - row["window_extra"]
                                if row["whole_extra"] is not None and row["window_extra"] is not None else None)
    return row
