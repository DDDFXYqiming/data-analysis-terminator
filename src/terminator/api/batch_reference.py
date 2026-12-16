"""Receiver-scoped access to an independently published benchmark.

Only one fixed company-wide aggregate can be registered per metric. This module
never queries the outside cohort, returns its sample counts, or exposes details.
"""
from __future__ import annotations

from calendar import monthrange
from collections import Counter
from decimal import Decimal
import hashlib
import json
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError


MIN_STORES=2
MIN_ROWS=20
_STABLE=r"^[a-zA-Z0-9][a-zA-Z0-9_-]{0,47}$"


class PublishedReference(BaseModel):
    model_config=ConfigDict(extra="forbid",strict=True)
    id: str=Field(pattern=_STABLE)
    metric: str=Field(pattern=_STABLE)
    scope: Literal["company"]="company"
    period: str=Field(pattern=r"^[0-9]{4}(0[1-9]|1[0-2])$")
    version: int=Field(ge=1)
    field: str=Field(pattern=_STABLE)
    month_field: str=Field(pattern=_STABLE)
    value: float=Field(ge=0,le=100,allow_inf_nan=False)
    precision: int=Field(ge=0,le=2)
    outside_samples: dict[str,list[int]]=Field(max_length=384)


def reference_catalog(raw,org,metrics):
    if not isinstance(raw,list) or len(raw)>16:
        return {}
    # Publication errors never disable base regional reports. Conflicting
    # candidates all fail closed instead of picking the first one.
    entries=[]
    ids=Counter(r.get("id") for r in raw if isinstance(r,dict) and isinstance(r.get("id"),str))
    signatures=Counter(r.get("metric") for r in raw if isinstance(r,dict) and isinstance(r.get("metric"),str))
    for record in raw:
        try:
            ref=PublishedReference.model_validate(record)
            if int(ref.period[:4])<1:
                continue
            monthrange(int(ref.period[:4]),int(ref.period[4:]))
        except (ValidationError,ValueError):
            continue
        if ids[ref.id]!=1 or signatures[ref.metric]!=1 or ref.metric not in metrics:
            continue
        if Decimal(str(ref.value)).as_tuple().exponent < -ref.precision:
            continue
        if any(key not in org or org[key]["kind"]!="region" or len(group)>384 or any(n<0 for n in group)
               for key,group in ref.outside_samples.items()):
            continue
        entries.append(ref)
    return {ref.id:ref for ref in entries}


def for_role(plan,role_id,ref):
    role=plan["roles"][role_id]
    return role["kind"]=="region" and any(b.get("metric")==ref.metric and not b.get("detail")
                                        for b in role["blocks"].values())


def approved_options(plan,role_id):
    role=plan["roles"][role_id]
    options=[]
    for ref in plan["references"].values():
        if for_role(plan,role_id,ref) and set(role["permitted"])&ref.outside_samples.keys():
            label=next(b["label"] for b in role["blocks"].values() if b.get("metric")==ref.metric and not b.get("detail"))
            options.append({"id":ref.id,"label":"总部参考值 · "+label})
    return options


def compare_policy(cfg,plan,entry,ref_id,version=None):
    """Recheck both audience and published data contract every time it is read."""
    ref=plan["references"].get(ref_id)
    if not ref or entry["objectId"] not in ref.outside_samples or not for_role(plan,entry["roleId"],ref):
        return None,"当前区域未获准查看该参照"
    sizes=ref.outside_samples[entry["objectId"]]
    if len(sizes)<MIN_STORES or min(sizes)<MIN_ROWS:
        return None,"外部汇总未达到最小样本要求"
    data=cfg["data"]
    if str(data.get("target_month") or "").strip()!=ref.period or (version is not None and ref.version!=version):
        return None,"总部参照期间或数据版本与当前方案不符"
    raw=plan["metrics"][ref.metric]
    ms=raw.get("measures",[])
    if data.get("row_filters") or data.get("_corrections") or data.get("month_field","data_month")!=ref.month_field or (
        raw.get("module")!="aggregate" or any(raw.get(k) for k in ("filters","period","dimensions","inputs","order_by","having"))
        or len(ms)!=1 or ms[0].get("op")!="avg" or ms[0].get("field")!=ref.field or ms[0].get("unit")!="%"
        or ms[0].get("precision",0)!=ref.precision or ms[0].get("weight")
    ):
        return None,"本区口径与获准总部参照不一致"
    role=plan["roles"][entry["roleId"]]
    matching=[b["id"] for b in entry["blocks"] if role["blocks"][b["id"]].get("metric")==ref.metric]
    if not matching:
        return None,"当前版本未选中同口径百分比指标"
    return ref,None


def publication_stamp(ref):
    return hashlib.sha256(json.dumps(ref.model_dump(),sort_keys=True,separators=(",",":")).encode()).hexdigest()


def safe_rows(compare):
    return [
        ["本区同口径值",compare["local"]],
        ["总部参考值",compare["company"]],
        ["参考范围","全公司已发布汇总（不含外区明细）"],
        ["期间",compare["period"]],
        ["单位及口径","% · 同期间同字段的订单百分比均值"],
    ]
