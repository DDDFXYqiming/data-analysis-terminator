"""Explicit report-block sample scope; global aggregates are not filtered."""
from __future__ import annotations

from collections import Counter
from contextlib import closing
from dataclasses import replace
import json
from pathlib import Path
from typing import Callable

from terminator.analysis.portable.definition import TEXT
from terminator.analysis.portable.query import Predicate, Query
from terminator.business_rules import (
    Contract, OPERATING_UNIT_REQUIRED, OperatingDayBasis, RuleError, RuleStore, SampleBlock, SampleTarget, disposition, exact_ranking_inputs,
    fingerprint, live_operating_day_basis, ranking_contract, rule_directory,
)


def native_sample_table(block):
    return (block.get("type")=="table" and block.get("rows") in (None,"","items")
            and not any(block.get(k) for k in ("nested","row_filter","table_order","table_view","detail_fields","province_column","ledger_only")))


def registered_blocks(cfg):
    """Discover only uniquely identified report-native blocks, never infer by title or position."""
    sections={sec["id"]:(sec.get("title") or sec["id"]) for ch in cfg["report"].get("chapters",[])
              for sec in ch.get("sections",[]) if sec.get("id")}
    nodes=((cfg.get("render") or {}).get("content_templates") or {}).get("sections") or {}
    def walk(blocks):
        for b in blocks:
            if isinstance(b,dict):
                yield b
                if b.get("type")=="row":
                    yield from walk(b.get("blocks",[]))
    known=[(section,b) for section in sections for b in walk((nodes.get(section) or {}).get("blocks",[]))
           if isinstance(b.get("business_sample_id"),str) and b["business_sample_id"]]
    counts=Counter(b["business_sample_id"] for _,b in known)
    return [(section,b,sections[section]) for section,b in known if counts[b["business_sample_id"]]==1 and native_sample_table(b)]


def stable_shop_fields(directory: Path, profile: str) -> set[str]:
    """An install operator certifies true raw keys independently of an editable report."""
    p=directory/"business_rule_shop_keys.json"
    try:
        if not p.is_file() or p.is_symlink() or p.stat().st_size>128_000:
            return set()
        policy=json.loads(p.read_text(encoding="utf-8"))
        fields=policy.get(profile) if isinstance(policy,dict) else None
        return {x for x in fields if isinstance(x,str) and x} if isinstance(fields,list) else set()
    except (OSError,ValueError):
        return set()


def sample_signature(target,query,units):
    return fingerprint({"purpose":"sample","target":target.model_dump(),"ranking":ranking_contract(target.ranking,query,units)})


def picked_sample(
    target: SampleBlock, actual: SampleBlock, *, trustworthy_shop_keys: set[str],
    contract: Contract, query: Query, execute: Callable[[Query,str],dict], threshold: int, units: OperatingDayBasis,
) -> dict | None:
    """Both queries start from the already authorized report scope.

    The only additional predicate is membership in the agreed shop keys. A
    different table using the same metric keeps the original metric result.
    Unverified days are never an instruction to remove someone's orders.
    """
    if target!=actual or target.metric!=contract.metric:
        return None
    if type(threshold) is not int or not 1<=threshold<=3650:
        raise RuleError("样本规则缺少明确营业天数门槛")
    dimension=next((d for d in query.spec.dimensions if d.key==contract.shop),None)
    if (dimension is None or dimension.field!=actual.shop_key_field or dimension.field not in trustworthy_shop_keys
        or query.types.get(dimension.field) not in TEXT or dimension.grain):
        raise RuleError("缺已登记的稳定门店键，不能按店名推断要排除的订单")
    scope,grouped,total=exact_ranking_inputs(contract,query,execute,units=units)
    observed=disposition(contract,grouped,total,threshold)
    keep=tuple(entry["row"][contract.shop] for entry in observed["rows"] if entry["status"]!="new")
    unverified=tuple(entry["row"][contract.shop] for entry in observed["rows"] if entry["status"]=="missing")
    if len(keep)>500:
        raise RuleError("可核门店超过 500 家，请缩小此子表的范围")
    if not keep:
        # All exact scoped rows belong to excluded shops; nothing to check in the subtable.
        subset={**grouped,"items":[],"total":0,"groups":0}
        actual_total=0
    elif not observed["new"]:
        subset,actual_total=grouped,total
    else:
        narrowed=replace(query,where=(*query.where,Predicate(dimension.field,"in",keep)))
        _,subset,actual_total=exact_ranking_inputs(contract,narrowed,execute,units=units)
        if actual_total>total:
            raise RuleError("子表的实际有效订单大于原授权范围，未使用该规则")
    # The renderer receives a single explicit block override; this value does
    # not replace the profile's metric result dictionary or distinct total.
    result=disposition(contract,subset,actual_total,None)
    return {"contract":scope,"section":target.section,"block_id":target.block_id,"metric":target.metric,
            "rows":[x["row"] for x in result["rows"]],"excluded_shops": observed["new"],"unverified_shop_keys":unverified,
            "total_orders":total,"subtable_orders":actual_total,"threshold":threshold}


def report_subtables(source, profile, context, metrics, result, rules, month):
    """Add a view indexed by stable table identity; the metric stays reusable."""
    from terminator.analysis.portable.definition import AnalysisSpec
    from terminator.analysis.portable.duckdb import execute
    from terminator.analysis.portable.query import bind
    from terminator.data import dataset
    from terminator.data.source import local
    from terminator.logger import get_logger

    sample_rules=[s for s in rules if s.purpose=="sample" and isinstance(s.target,SampleTarget)]
    if not sample_rules or not local(context["data_profile"]):
        return result
    allowed=stable_shop_fields(rule_directory(source),source.name)
    units=live_operating_day_basis(source)
    bindings=registered_blocks(profile)
    output=dict(result)
    log=get_logger(__name__)
    eligible={(section,b["business_sample_id"],b.get("metric")) for section,b,_ in bindings}
    for metric in metrics:
        mid=metric["id"]
        related=[s for s in sample_rules if s.target.block.metric==mid
                 and (s.target.block.section,s.target.block.block_id,mid) in eligible]
        data=output.get(mid)
        if not related or not data or data.get("_error") or metric.get("module")!="aggregate":
            continue
        spec=AnalysisSpec.model_validate({k:v for k,v in metric.items() if k not in {"id","module","title","desc"}})
        query=bind(spec,context)
        view={}
        for block_id in {s.target.block.block_id for s in related}:
            relevant=[s for s in related if s.target.block.block_id==block_id]
            active=[r for sig in {s.contract for s in relevant}
                    if (r:=RuleStore.active([s for s in relevant if s.contract==sig],month))]
            if not active:
                continue
            try:
                compatible=[s for s in active if s.contract==sample_signature(s.target,query,units)
                            and s.target.block.shop_key_field in allowed]
                if len(compatible)!=1:
                    raise RuleError("子表原口径或已核门店身份变化")
                state=compatible[0]
                snapshot=context.get("snapshot") or dataset.current(source,context["data_profile"])
                if data.get("version")!=snapshot.version or data.get("datasetId")!=snapshot.dataset:
                    raise RuleError("子表与真实结果不在同一数据版本")
                with closing(dataset.connect(snapshot.path)) as conn:
                    row=picked_sample(state.target.block,state.target.block,trustworthy_shop_keys=allowed,
                                      contract=state.target.ranking,query=query,
                                      execute=lambda q,m:execute(q,m,snapshot,connection=conn),threshold=state.threshold,units=units)
                view[block_id]={k:v for k,v in row.items() if k!="unverified_shop_keys"}
                view[block_id].update(unverified=len(row["unverified_shop_keys"]),rule_version=state.version,period=month)
                log.info("business subtable profile=%s metric=%s version=%d dataset=%s period=%s orders=%d whole=%d",
                         source.name,mid,state.version,snapshot.version,month,row["subtable_orders"],row["total_orders"])
            except (ValueError,RuntimeError) as exc:
                view[block_id]={"metric":mid,"review":OPERATING_UNIT_REQUIRED if str(exc)==OPERATING_UNIT_REQUIRED else "子表范围或门店依据已变化，未排除任何订单"}
        if view:
            output[mid]={**data,"businessSubtables":view}
    return output


def subtable_display(data,block):
    bid=block.get("business_sample_id")
    if not isinstance(bid,str) or not native_sample_table(block) or data.get("pivotSeries"):
        return None
    sample=(data.get("businessSubtables") or {}).get(bid)
    if not isinstance(sample,dict) or sample.get("metric")!=block.get("metric"):
        return None
    if "review" in sample:
        return sample
    return {**sample,"note":f"子表规则 v{sample['rule_version']} · 本表有效订单 {sample['subtable_orders']:,} / "
                            f"全区 {sample['total_orders']:,} · 排除 {sample['excluded_shops']} 家，"
                            f"{sample['unverified']} 家缺营业天数依据，仍保留。"}
