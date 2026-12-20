"""Prepare one explicit shared-rule declaration for the existing operation receipt."""
from __future__ import annotations

from terminator.analysis.portable.definition import NUMERIC
from terminator.analysis.portable.duckdb import execute
from terminator.analysis.portable.query import bind
from terminator.analysis.shared_thresholds import (
    SOURCE_REQUIRED, DeclaredRule, analysis_spec, compile_rules, locations, plan, states_for, unbound_metrics,
)
from terminator.business_rules import RuleError, observed_rules, period_of
from terminator.data import dataset
from terminator.data.source import local


def require_local(cfg):
    if cfg["data"].get("connected_read_only") is True or not local(cfg["data"]):
        raise RuleError(SOURCE_REQUIRED)


def catalog(cfg, rules):
    """Only suggest exact raw numeric count/present pairs, never guess by label or threshold."""
    require_local(cfg)
    types = cfg["data"].get("field_types") or {}
    candidates = {}
    owners = {(b.metric, b.measure): rule.declaration.id
              for rule in rules.values() for b in rule.declaration.bindings}
    for metric in cfg["metrics"]["metrics"]:
        if metric.get("module") != "aggregate":
            continue
        try:
            spec = analysis_spec(metric)
            spec.check_fields(types)
        except (TypeError, ValueError):
            continue
        for denominator in spec.measures:
            field = denominator.field
            if denominator.op != "present" or types.get(field) not in NUMERIC:
                continue
            for count in spec.measures:
                conditions = count.where or []
                if (count.op != "count" or count.field or len(conditions) >= 16
                        or conditions != (denominator.where or [])
                        or any(c.field == field and c.op != "not_null" for c in [*spec.filters, *conditions])):
                    continue
                candidates.setdefault(field, []).append({
                    "metric": metric["id"], "title": str(metric.get("title") or metric["id"]),
                    "measure": count.key, "denominator": denominator.key,
                    "owner": owners.get((metric["id"], count.key)),
                })
    return candidates


def proposed_config(cfg, declaration: DeclaredRule, replace: bool):
    require_local(cfg)
    old = plan(cfg)
    previous = old.get(declaration.id)
    if replace != (previous is not None):
        raise RuleError("规则 ID 已存在或已被移除，请重新打开方案")
    if previous:
        # Rule conditions change only in the already-existing version approval step.
        stable = lambda d: d.model_dump(exclude={"bindings"})
        if stable(previous.declaration) != stable(declaration):
            raise RuleError("编辑绑定不能改规则的原始字段、单位或初始条件；请用已有规则审阅流程")
        if previous.declaration.bindings == declaration.bindings:
            raise RuleError("绑定没有变化")
    metrics = cfg["metrics"]
    raw = list(metrics.get("shared_thresholds") or [])
    updated = declaration.model_dump(exclude_none=True)
    if previous:
        raw = [updated if item["id"] == declaration.id else item for item in raw]
    else:
        raw.append(updated)
    next_cfg = {**cfg, "metrics": {**metrics, "shared_thresholds": raw}}
    after = plan(next_cfg)
    return next_cfg, old, after


def _counts(cfg, metrics, slots, snap):
    by_id = {m["id"]: m for m in metrics}
    grouped = {}
    for metric, measure, denom in slots:
        grouped.setdefault(metric, set()).update((measure, denom))
    found = {}
    for metric, keys in grouped.items():
        spec = analysis_spec(by_id[metric])
        whole = spec.model_copy(update={
            "dimensions": [], "sort": [], "limit": 1,
            "measures": [m for m in spec.measures if m.key in keys],
        })
        outcome = execute(bind(whole, {"data_profile": cfg["data"]}), metric, snap)
        if not outcome.get("complete") or len(outcome.get("items", ())) != 1:
            raise RuleError("没有可确认的完整原始数据预览")
        found[metric] = outcome["items"][0]
    return found


def review_bindings(path, cfg, declaration, replace):
    new_cfg, old, new = proposed_config(cfg, declaration, replace)
    snap = dataset.current(path, cfg["data"])
    states = observed_rules(path)
    period = period_of(cfg["data"])
    before_metrics, before_facts = compile_rules(cfg, old, states, period)
    after_metrics, after_facts = compile_rules(new_cfg, new, states, period)
    previous = old.get(declaration.id)
    rule = new[declaration.id]
    before_slots = {(b.metric,b.measure): b for b in previous.declaration.bindings} if previous else {}
    after_slots = {(b.metric,b.measure): b for b in declaration.bindings}
    keys = sorted(before_slots.keys() | after_slots.keys())
    before_args = [(*key, (before_slots.get(key) or after_slots[key]).denominator) for key in keys]
    after_args = [(*key, (after_slots.get(key) or before_slots[key]).denominator) for key in keys]
    before = _counts(cfg, before_metrics, before_args, snap)
    after = _counts(new_cfg, after_metrics, after_args, snap)
    refs = locations(cfg, {metric for metric,_ in keys})

    def display(rows, facts, slots, metric, measure, denom):
        values = rows[metric]
        count, valid = values.get(measure), values.get(denom)
        if type(count) is not int or type(valid) is not int:
            raise RuleError("核对结果缺少真实计数或分母")
        if (metric,measure) not in slots:
            return f"未绑定（原指标计数 {count}，有效 {valid}；不是阈值命中）"
        item = facts[metric][measure]
        return f"{item['text']}：{count if valid else '留空'} / {valid}"

    lines = [f"本地真实数据 v{snap.version} · 规则「{declaration.label}」"]
    if previous and previous.signature != rule.signature and states_for(previous, states):
        lines.append("跟随目标已变化：旧批准不继承，保存后先使用方案初始口径；需另行预览并确认新目标的规则版本。")
    if not previous:
        lines.append("只登记本次所列绑定和初始口径，不确认新规则版本。")
    for key, lhs, rhs in zip(keys,before_args,after_args,strict=True):
        metric,measure = key
        marker = "新增绑定" if key not in before_slots else "解除绑定" if key not in after_slots else "保留或调整"
        lines.append(f"{marker}　{metric}/{measure}："
                     + display(before,before_facts,before_slots,*lhs) + " → "
                     + display(after,after_facts,after_slots,*rhs))
        if linked := refs.get(metric):
            lines.append("引用　" + "；".join(f"{x['kind']} {x['label']}" for x in linked))
    unbound = unbound_metrics(new_cfg, rule)
    if unbound:
        lines.append("已有条件但未绑定，不会改动：" + "、".join(f"{x['metric']}/{x['measure']}" for x in unbound))
    lines.append("只保存这一项绑定；原指标定义、权限筛选和已有成品不变。")
    return lines
