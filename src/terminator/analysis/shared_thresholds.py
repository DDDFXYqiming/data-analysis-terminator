"""Explicitly compile versioned numerical threshold rules into existing aggregate predicates."""
from __future__ import annotations

import re
from contextlib import contextmanager
from dataclasses import dataclass
from functools import partial
from typing import Literal

from elasticsearch import ApiError, TransportError
from pydantic import BaseModel, ConfigDict, Field, model_validator

from terminator.analysis.portable.definition import AnalysisSpec, Condition, NUMERIC
from terminator.analysis.portable.duckdb import execute
from terminator.analysis.portable.query import bind
from terminator.business_rules import (
    RuleConflict, RuleError, RuleStore, SharedThresholdTarget, ThresholdCriterion, fingerprint,
)
from terminator.data.source import local

PURPOSE = "shared_threshold"
SOURCE_REQUIRED = "共享阈值需要本方案可重算的本地原始数值列，或已授权具体 ES 索引的原始数值列；只有预计算标签时不能换口径"
OPS = {"gt": ">", "gte": "≥", "lt": "<", "lte": "≤"}
_ES_NAME = re.compile(r"[a-z0-9][a-z0-9_.-]{0,254}", re.ASCII)


@dataclass(frozen=True)
class ElasticSource:
    identity: str
    revision: str

    @property
    def short(self):
        return self.revision[:16]


def es_name(data):
    name = data.get("es_index")
    if not isinstance(name, str) or not _ES_NAME.fullmatch(name):
        raise RuleError(f"旧 ES 必须使用方案已保存的具体索引，不从默认索引猜来源。{SOURCE_REQUIRED}")
    return name


def elastic_source(data, es, settings):
    from terminator.api.profile_sources import verify_saved_source
    from terminator.data.auxiliary_evidence import connection_stamp
    from terminator.data.revisions import index_revision

    index = es_name(data)
    verify_saved_source(data, es)
    stamp = index_revision(es, index)
    origin = connection_stamp(settings)
    if not origin or not stamp or not stamp[0]:
        raise RuleError("无法核实已授权 ES 索引和来源版本；不读取别名，不生成可确认的共享规则结果")
    identity = "es_" + fingerprint((origin, index, stamp[0]))[:32]
    return ElasticSource(identity, fingerprint((identity, stamp)))


@dataclass(frozen=True)
class ReadSource:
    context: dict
    snapshot: object | None = None
    elastic: ElasticSource | None = None
    settings: object | None = None

    def executor(self, stack):
        if self.elastic:
            from terminator.analysis.portable.runtime import open_executor

            return open_executor(stack, self.context, self.context["es_index"])
        return partial(execute, snap=self.snapshot)

    def basis(self):
        return self.elastic.revision if self.elastic else self.snapshot.info()

    def display(self):
        return {"dataVersion": None, "sourceRevision": self.elastic.short} if self.elastic else {
            "dataVersion": self.snapshot.version}

    def label(self):
        return f"ES 来源 {self.elastic.short}" if self.elastic else f"本地数据 v{self.snapshot.version}"

    def verify(self):
        if self.elastic and elastic_source(self.context["data_profile"], self.context["es"], self.settings) != self.elastic:
            raise RuleConflict("ES 来源版本已变化，请重新读取并预览共享规则")


@contextmanager
def read_source(path, cfg):
    data = cfg["data"]
    context = {"data_profile": data}
    if local(data):
        from terminator.data import dataset

        yield ReadSource(context, snapshot=dataset.current(path, data))
    else:
        from terminator.config.settings import get_settings
        from terminator.data.es_client import create_es_client

        settings = get_settings()
        index = es_name(data)
        try:
            with create_es_client(settings) as es:
                proof = elastic_source(data, es, settings)
                yield ReadSource({**context, "es": es, "es_index": index}, elastic=proof, settings=settings)
        except (ApiError, TransportError) as exc:
            raise RuleError("无法读取已授权 ES 来源的完整原始数值；请核对连接、映射或权限") from exc


def binding_source(cfg):
    """Revision for the existing binding operation, not a browser-provided field."""
    if local(cfg["data"]):
        return None
    with read_source(cfg["_dir"], cfg) as source:
        return source.elastic


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)


class Binding(Strict):
    metric: str = Field(min_length=1, max_length=96)
    measure: str = Field(min_length=1, max_length=63)
    denominator: str = Field(min_length=1, max_length=63)
    mode: Literal["follow", "baseline", "fixed"] = "follow"
    version: int | None = Field(default=None, ge=1)

    @model_validator(mode="after")
    def fixed_version(self):
        if (self.mode == "fixed") != (self.version is not None):
            raise ValueError("固定口径必须指定已确认版本，跟随和基准不填版本")
        if self.measure == self.denominator:
            raise ValueError("命中计数和有效分母必须是独立度量")
        return self


class DeclaredRule(Strict):
    id: str = Field(pattern=r"^[A-Za-z_][A-Za-z0-9_.-]{0,63}$")
    label: str = Field(min_length=1, max_length=80, pattern=r"^[^<>\r\n]+$")
    field: str = Field(min_length=1, max_length=96)
    unit: str = Field(min_length=1, max_length=30, pattern=r"^[^<>\r\n]+$")
    baseline: ThresholdCriterion
    bindings: list[Binding] = Field(min_length=1, max_length=30)


@dataclass(frozen=True)
class Rule:
    declaration: DeclaredRule
    target: SharedThresholdTarget
    signature: str


def analysis_spec(metric):
    return AnalysisSpec.model_validate({
        k: v for k, v in metric.items() if k not in {"id", "module", "title", "desc"}
    })


def plan(cfg, es_source: ElasticSource | None = None) -> dict[str, Rule]:
    raw = cfg["metrics"].get("shared_thresholds")
    if raw is None or raw == []:
        return {}
    if not isinstance(raw, list) or len(raw) > 30:
        raise RuleError("方案共享阈值须为最多 30 条已明确登记的规则")
    data = cfg["data"]
    is_local = local(data)
    if not is_local and es_source is None:
        es_name(data)
        raise RuleError(SOURCE_REQUIRED)
    metrics = {m["id"]: m for m in cfg["metrics"]["metrics"]}
    types = data.get("field_types") or {}
    source = data.get("dataset_id") if is_local else es_source.identity
    occupied = set()
    rules = {}
    for item in raw:
        decl = DeclaredRule.model_validate(item)
        declared_type = types.get(decl.field)
        if (declared_type not in NUMERIC or not isinstance(source, str)
                or (not is_local and (data.get("field_roles") or {}).get(decl.field) == "display")):
            raise RuleError(f"规则「{decl.label}」缺原始数值字段「{decl.field}」。{SOURCE_REQUIRED}")
        # Expanding the actual affected slots is a new decision. A relabel,
        # grouping edit or a read-only baseline/fixed comparison does not
        # expand that set and must not silently invalidate it.
        following = sorted((x.metric, x.measure, x.denominator) for x in decl.bindings if x.mode == "follow")
        # Keep cross-period runs on the same confirmed definition, but do not
        # inherit an ES approval after changing the saved permission/filter scope.
        basis = following
        if not is_local:
            basis = (following, data.get("row_filters"), data.get("date_field"), data.get("month_field"),
                     data.get("timezone"),
                     [(mid, {key: metrics.get(mid, {}).get(key) for key in ("filters", "period", "timezone")})
                      for mid in sorted({item[0] for item in following})])
        target = SharedThresholdTarget(rule_id=decl.id, field=decl.field, field_type=declared_type,
                                       unit=decl.unit, source=source, binding_basis=fingerprint(basis))
        if decl.id in rules:
            raise RuleError(f"共享规则 id 重复：{decl.id}")
        if not any(x.mode == "follow" for x in decl.bindings):
            raise RuleError(f"共享规则「{decl.label}」需至少一个明确跟随的度量")
        for part in decl.bindings:
            slot = (part.metric, part.measure)
            if slot in occupied:
                raise RuleError(f"有多个共享阈值绑定同一度量：{part.metric}/{part.measure}")
            occupied.add(slot)
            metric = metrics.get(part.metric)
            if metric is None or metric.get("module") != "aggregate":
                raise RuleError(f"目标「{part.metric}」不是当前方案原始数据的汇总指标")
            spec = analysis_spec(metric)
            spec.check_fields(types)
            measures = {m.key: m for m in spec.measures}
            numerator, denominator = measures.get(part.measure), measures.get(part.denominator)
            if (numerator is None or numerator.op != "count" or numerator.field
                    or denominator is None or denominator.op != "present" or denominator.field != decl.field
                    or list(numerator.where or ()) != list(denominator.where or ())):
                raise RuleError(f"「{part.metric}/{part.measure}」必须用同底集的计数和原始值有效分母")
            if any(cond.field == decl.field and cond.op != "not_null" for cond in
                   [*spec.filters, *(numerator.where or ())]):
                raise RuleError(f"「{part.metric}/{part.measure}」已写死该字段的筛选；请明确解除冲突再绑定")
            if len(numerator.where or ()) >= 16:
                raise RuleError(f"「{part.metric}/{part.measure}」没有可用的共享筛选位置")
        signature = fingerprint((PURPOSE, target.model_dump(exclude_none=True)))
        rules[decl.id] = Rule(decl, target, signature)
    return rules


def states_for(rule, states):
    return [x for x in states if x.purpose == PURPOSE and x.contract == rule.signature
            and isinstance(x.target, SharedThresholdTarget) and x.target.test is not None
            and x.target.model_copy(update={"test": None}) == rule.target]


def select(rule: Rule, slot: Binding, states, period):
    available = states_for(rule, states)
    if slot.mode == "fixed":
        picked = next((x for x in available if x.version == slot.version and x.enabled), None)
        if picked is None:
            raise RuleError(f"「{slot.metric}/{slot.measure}」的固定版本不存在或不属于当前原字段")
    elif slot.mode == "follow":
        picked = RuleStore.active(available, period)
    else:
        picked = None
    return (picked.target.test if picked else rule.declaration.baseline), (picked.version if picked else None)


def condition(rule: Rule, test: ThresholdCriterion):
    if rule.target.field_type == "integer" and isinstance(test.value, float) and not test.value.is_integer():
        raise RuleError(f"字段「{rule.target.field}」是整数，阈值也应为整数")
    value = int(test.value) if rule.target.field_type == "integer" else test.value
    return Condition(field=rule.target.field, op=test.op, value=value).model_dump()


def describe(rule, test, picked, mode):
    version = f"v{picked}" if picked else ("方案基准" if mode == "baseline" else "方案初始口径")
    return f"{rule.declaration.label} {OPS[test.op]} {test.value} {rule.target.unit}（{version}；缺失不进入有效分母）"


def compile_rules(cfg, rules, states, period):
    original = cfg["metrics"]["metrics"]
    if not rules:
        return original, {}
    changes = {}
    facts = {}
    for rule in rules.values():
        for slot in rule.declaration.bindings:
            test, picked = select(rule, slot, states, period)
            changes.setdefault(slot.metric, {})[slot.measure] = condition(rule, test)
            facts.setdefault(slot.metric, {})[slot.measure] = {
                "rule_id": rule.declaration.id, "period": period,
                "rule_version": picked, "denominator": slot.denominator,
                "mode": slot.mode, "text": describe(rule, test, picked, slot.mode),
            }
    return [
        {**m, "measures": [{**x, "where": [*(x.get("where") or ()), changes[m["id"]][x["key"]]]}
                           if x["key"] in changes[m["id"]] else x for x in m["measures"]]}
        if m["id"] in changes else m for m in original
    ], facts


def attach_results(results: dict, facts: dict, *, es_source: ElasticSource | None = None) -> dict:
    # A valid sample pool with zero hits is 0. If nothing was reported, the
    # count is undisclosed in delivered rows instead of manufacturing a 0.
    return_dict = dict(results)
    for name, slots in facts.items():
        record = results.get(name)
        if not isinstance(record, dict) or not isinstance(record.get("items"), list):
            continue
        def presented(row):
            return {**row, **{key: None for key, fact in slots.items() if row.get(fact["denominator"]) == 0}}
        rows = [presented(row) for row in record["items"]]
        version = record.get("version")
        published = slots
        if type(version) is int and version > 0:
            published = {key: {**fact, "source_version": version,
                               "text": fact["text"] + f" · 数据 v{version}"} for key, fact in slots.items()}
        elif es_source is not None:
            published = {key: {**fact, "source_revision": es_source.short,
                               "text": fact["text"] + f" · ES 来源 {es_source.short}"} for key, fact in slots.items()}
        return_dict[name] = {
            **record, "items": rows,
            **({"values": presented(record["values"])} if isinstance(record.get("values"), dict) else {}),
            "columns": [{**c, "nullable": True} if c.get("key") in slots else c
                        for c in record.get("columns", ())],
            "sharedThresholds": published,
        }
    return return_dict


def evaluate(cfg, rules, rule, states, period, execute_analysis, start=None, end=None):
    metrics, facts = compile_rules(cfg, rules, states, period)
    by_id = {m["id"]: m for m in metrics}
    requested = {}
    for slot in rule.declaration.bindings:
        requested.setdefault(slot.metric, set()).update((slot.measure, slot.denominator))
    checked = complete_counts(cfg, by_id, requested, execute_analysis, start, end)
    results = []
    for slot in rule.declaration.bindings:
        row, total = checked[slot.metric]
        if type(row.get(slot.denominator)) is not int or type(row.get(slot.measure)) is not int:
            raise RuleError("响应中缺少确认所需的真实计数")
        denom = row[slot.denominator]
        results.append({**slot.model_dump(), **facts[slot.metric][slot.measure],
                        "denom": denom, "hits": row[slot.measure] if denom else None,
                        "excluded": total - denom})
    return results


def complete_counts(cfg, by_id, requested, execute_analysis, start=None, end=None):
    context = {"data_profile": cfg["data"], "start_date": start, "end_date": end}
    checked = {}
    for metric, keys in requested.items():
        original = analysis_spec(by_id[metric])
        total = original.model_copy(update={
            "dimensions": [], "sort": [], "limit": 1,
            "measures": [m for m in original.measures if m.key in keys],
        })
        overview = execute_analysis(bind(total, context), metric)
        rows = overview.get("items", ())
        if len(rows) != 1 or not overview.get("complete"):
            raise RuleError("不能复算同底集的完整分母，未生成可确认预览")
        checked[metric] = rows[0], overview["total"]
    return checked


def published_notes(measure_slots, configs):
    if not isinstance(measure_slots, dict) or not isinstance(configs, list):
        return
    for i, column in enumerate(configs, 1):
        if not isinstance(column, dict):
            continue
        if fact := measure_slots.get(str(column.get("key", ""))):
            if isinstance(fact, dict) and isinstance(fact.get("text"), str):
                yield i, fact


def locations(cfg, metrics):
    from terminator.config.fact_references import finding_metric_ids, prose_metric_ids

    result = {}
    upstream = {m["id"]: {value for value in m["inputs"].values() if isinstance(value, str)}
                for m in cfg["metrics"]["metrics"] if isinstance(m.get("inputs"), dict)}
    # Report dependencies already explicitly declared in the saved metrics.
    # Unlike a rule binding these explanatory links do not rewrite anything.
    affected = {mid: {mid} for mid in metrics}
    for _ in upstream:
        changed = False
        for mid, deps in upstream.items():
            origins = set().union(*(affected.get(parent, set()) for parent in deps))
            grew = origins - affected.get(mid, set())
            if grew:
                affected.setdefault(mid, set()).update(grew)
                changed = True
        if not changed:
            break

    def append(mid, kind, location):
        for origin in sorted(affected.get(mid, ())):
            if not isinstance(location, str):
                continue
            name = location if origin == mid else f"{mid} → {location}"
            item = {"kind": kind if origin == mid else f"下游/{kind}", "label": name[:200]}
            if item not in result.setdefault(origin, []):
                result[origin].append(item)

    render = cfg.get("render") or {}
    def blocks(rows, section):
        for index, row in enumerate(rows or [], 1):
            if not isinstance(row, dict):
                continue
            if row.get("type") == "row":
                blocks(row.get("blocks"), section)
            else:
                where = f"{section} · {row.get('title') or f'内容块 {index}'}"
                if not row.get("ledger_only"):
                    append(row.get("metric"), "正文/" + str(row.get("type") or "table"), where)
                for mid in sorted({*prose_metric_ids(row), *finding_metric_ids(row)}):
                    append(mid, "正文引用", where)
    for section, content in ((render.get("content_templates") or {}).get("sections") or {}).items():
        if isinstance(content, dict):
            blocks(content.get("blocks"), section)
    for name, ledger in (render.get("ledgers") or {}).items():
        if isinstance(ledger, dict):
            for sheet in ledger.get("sheets") or ():
                if isinstance(sheet, dict):
                    append(sheet.get("metric") or ledger.get("metric"), "Excel", str(sheet.get("sheet_name") or name))
    return result


def unbound_metrics(cfg, rule):
    chosen = {(x.metric, x.measure) for x in rule.declaration.bindings}
    found = []
    for metric in cfg["metrics"]["metrics"]:
        if metric.get("module") != "aggregate":
            continue
        for measure in metric.get("measures") or ():
            tests = [*(metric.get("filters") or ()), *(measure.get("where") or ())]
            if ((metric["id"], measure.get("key")) not in chosen and any(
                isinstance(p, dict) and p.get("field") == rule.target.field and p.get("op") in OPS for p in tests
            )):
                found.append({"metric": metric["id"], "measure": measure["key"]})
    return found
