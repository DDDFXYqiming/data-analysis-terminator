"""Review projections of confirmed business criteria. The existing delivery ledger owns decisions."""
from __future__ import annotations

import re
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from terminator.business_rules import Contract, RuleStore, TerminologyCriterion, disposition
from terminator.report_delivery_review import DeliveryCheck, stamp


class ExceptionCriterion(BaseModel):
    model_config=ConfigDict(extra="forbid",strict=True,frozen=True)
    days_below:int=Field(ge=1,le=3650)
    orders_above:int=Field(ge=0,le=100_000_000)



def store_exception_checks(
    rule: ExceptionCriterion, contract: Contract, grouped: dict, total: int, *,
    rule_version: int, month: str, location: str,
) -> list[DeliveryCheck]:
    """A match is an invitation to review, never a completed or accusatory finding."""
    view=disposition(contract,grouped,total,rule.days_below)
    entries=[]
    for entry in view["rows"]:
        row=entry["row"]
        key=row[contract.shop]
        count=row[contract.orders]
        status=entry["status"]
        if count<=rule.orders_above or status=="ranked":
            continue
        missing=status=="missing"
        if missing:
            title=f"{key} · 无法核实营业天数"
            reference=f"{month} · {key} 有效订单 {count:,}；营业天数缺失或不一致。规则 v{rule_version}。"
        else:
            title=f"{key} · 人工确认新店统计范围"
            reference=f"{month} · 营业 {int(row[contract.min_days])} 天、有效订单 {count:,}。规则 v{rule_version}。"
        token=stamp("confirmed-business-exception",rule_version,contract.metric,month,key,status,rule.model_dump())[:24]
        entries.append(DeliveryCheck(id=token,kind="suggested",rule="business_exception",title=title,
            detail=f"界限：营业不足 {rule.days_below} 天且有效订单超过 {rule.orders_above:,}；不能自动判定已复核。",
            reference=reference,location=location,disclosure=missing))
    return entries


class NarrativeSegment(BaseModel):
    """Generated scope is attested by the caller; original/quoted segments are immutable."""
    model_config=ConfigDict(extra="forbid",strict=True,frozen=True)
    kind:Literal["generated_summary","human","quote","evidence","field"]
    text:str


_PROTECTED = re.compile(r"“[^”]*”|‘[^’]*’|「[^」]*」|『[^』]*』|\"[^\"\n]*\"|`[^`\n]*`|\{[^}\n]*\}|^\s*>[^\n]*",re.M)
_ABSOLUTE = re.compile(r"必然(?:导致|见效)|(?:已经|足以)(?:证明|证实)|决定性原因|一定(?:源于|导致|见效)|必定(?:改善|见效)")


def approved_narrative(rule:TerminologyCriterion, *, section:str, segments:list[NarrativeSegment],
                       generated:bool, causal_evidence:bool, rule_version:int, period:str):
    """Replace only a declared generated portion and clarify when human follow-up is required."""
    if section!=rule.section:
        return segments,[]
    issues=[]
    out=[]
    found_generated=False
    for segment in segments:
        if not generated or segment.kind!="generated_summary":
            out.append(segment);continue
        found_generated=True
        parts=[]
        free=[]
        pos=0
        for match in _PROTECTED.finditer(segment.text):
            free.append(segment.text[pos:match.start()])
            parts.extend((free[-1],match.group()))
            pos=match.end()
        free.append(segment.text[pos:])
        parts.append(free[-1])
        if any(re.search(r"[“”‘’「」『』\"\x60{}]",fragment) for fragment in free):
            out.append(segment)
            issues.append("摘要中有无法确认边界的引文或模板，未改写该段")
            continue
        pattern=re.compile(re.escape(rule.preferred)+"|"+re.escape(rule.source))
        for k in range(0,len(parts),2):
            parts[k]=pattern.sub(lambda m:rule.preferred if m.group()==rule.source else m.group(),parts[k])
        rewritten="".join(parts)
        out.append(segment.model_copy(update={"text":rewritten}))
        if rule.avoid_unsupported_causality and not causal_evidence and any(_ABSOLUTE.search(fragment) for fragment in free):
            issues.append("当前生成内容含有未经证据支持的确定因果表述，请人工核实")
    if not found_generated:
        issues.append("没有可确认的新生成摘要，未改写人工原话或旧成品")
    checks=[DeliveryCheck(id=stamp("confirmed-business-terminology",rule_version,section,period,reason)[:24],
          kind="suggested",rule="business_terminology", title="术语与文风需复核",detail=reason,
          reference=f"{period} · 确认规则 v{rule_version} · 推荐用语：{rule.preferred}",location=section)
            for reason in dict.fromkeys(issues)]
    return out,checks


def active_terminology(rules,month):
    relevant=[s for s in rules if s.purpose=="terminology" and s.terminology]
    active=(RuleStore.active([s for s in relevant if s.contract==key],month)
            for key in sorted({s.contract for s in relevant}))
    return {s.terminology.section:s for s in active if s}


def ungenerated_terminology_checks(rules,month):
    return [check for name,state in active_terminology(rules,month).items() for check in approved_narrative(
        state.terminology,section=name,segments=[],generated=False,causal_evidence=False,
        rule_version=state.version,period=month)[1]]


def exception_checks_for_report(parts, snapshot, month: str, rules, *, profile) -> list[DeliveryCheck]:
    from contextlib import closing
    from datetime import date, timedelta
    from terminator.analysis.portable.definition import AnalysisSpec
    from terminator.analysis.portable.duckdb import execute
    from terminator.analysis.portable.query import bind
    from terminator.business_rules import OPERATING_UNIT_REQUIRED, RuleError, exact_ranking_inputs, operating_day_basis, scoped_signature
    from terminator.data import dataset

    related=[s for s in rules if s.purpose=="exception"]
    by_hash={s.contract for s in related}
    active=[s for sig in sorted(by_hash) if (s:=RuleStore.active([r for r in related if r.contract==sig],month))]
    if not active:
        return []
    first=date.fromisoformat(month+"-01")
    last=(first.replace(day=28)+timedelta(days=4)).replace(day=1)-timedelta(days=1)
    metrics={m["id"]:m for m in parts["metrics"]["metrics"]}
    items=[]
    units=operating_day_basis(profile,parts["data"])
    with closing(dataset.connect(snapshot.path)) as conn:
        for rule in active:
            try:
                raw=metrics.get(rule.target.metric,{})
                if raw.get("module")!="aggregate":
                    raise RuleError("旧的榜单依据不再可用")
                spec=AnalysisSpec.model_validate({k:v for k,v in raw.items() if k not in {"id","module","title","desc"}})
                query=bind(spec,{"data_profile":parts["data"],"start_date":first.isoformat(),"end_date":last.isoformat()})
                if scoped_signature(rule.target,query,"exception",units)!=rule.contract:
                    raise RuleError("当前榜单的字段或口径已经变化")
                _,grouped,total=exact_ranking_inputs(rule.target,query,lambda q,m:execute(q,m,snapshot,connection=conn),units=units)
                items.extend(store_exception_checks(
                    ExceptionCriterion(days_below=rule.threshold,orders_above=rule.orders_above),
                    rule.target,grouped,total,rule_version=rule.version,month=month,location="门店排行"))
            except (RuleError,ValueError) as exc:
                items.append(DeliveryCheck(id=stamp("business-exception-unavailable",rule.version,month)[:24],
                    kind="suggested",rule="business_exception",title="门店异常条件无法核实",
                    detail=OPERATING_UNIT_REQUIRED if str(exc)==OPERATING_UNIT_REQUIRED else "当前版缺少原先已确认的门店、营业天数或有效订单口径；未自动判定没有异常。",
                    reference=f"{month} · 确认规则 v{rule.version}",location="门店排行",disclosure=True))
    return items
