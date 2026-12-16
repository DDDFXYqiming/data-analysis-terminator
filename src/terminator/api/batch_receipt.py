"""Authorization fingerprints are separate from immutable report inputs."""
from __future__ import annotations

import hashlib
import json

from terminator.api.batch_reference import compare_policy, publication_stamp


def signature(cfg, plan, entry, lineage, scope):
    """Stable description of the access boundary, not the current calculated result."""
    if not plan:
        return None
    receiver=entry["objectId"]
    role=plan["roles"].get(entry["roleId"])
    if not role or receiver not in role["permitted"] or not set(entry["formats"])<=set(role["formats"]):
        return None
    if not {b["id"] for b in entry["blocks"]}<=role["blocks"].keys():
        return None
    d=cfg["data"]
    _, stores=scope(cfg,plan,receiver,None,None)
    org=plan["org"]

    blocks=[]
    for out in entry["blocks"]:
        b=role["blocks"][out["id"]]
        mid=b.get("metric")
        metric=plan["metrics"].get(mid)
        if not metric or metric.get("module")!="aggregate":
            return None
        # A new numerical threshold or time interval in the same definition is
        # not a revocation of the previously authorized artifact. A column or
        # granularity change is treated conservatively.
        blocks.append([out["id"],mid,b.get("detail",False),b.get("type","table"),
                       metric.get("dimensions",[]),
                       [{k:v for k,v in m.items() if k in {"field","op","keys","weight","key"}}
                        for m in metric.get("measures",[])]])
    data=dict(dataset=d.get("dataset_id"),filters=d.get("row_filters",[]),region=plan["region"],store=plan["store"],
              objects=[(mid,org[mid]["kind"],org[mid].get("value")) for mid in sorted(lineage(org,receiver))],
              branch=[(org[r]["value"],key) for r,key in stores],summary=role.get("summary_only",False),blocks=blocks)
    if proof:=entry.get("referenceGrant"):
        current,_=compare_policy(cfg,plan,entry,proof["id"])
        if current is None or publication_stamp(current)!=proof["seal"]:
            return None
        data["referenceGrant"]=proof
    return hashlib.sha256(json.dumps(data,sort_keys=True,ensure_ascii=False,default=str).encode()).hexdigest()


def basis(cfg, plan, entries):
    """Operator-facing evidence; rules are never attached to files for other recipients."""
    declared={}
    for entry in entries:
        for block in entry["blocks"]:
            mid=plan["roles"][entry["roleId"]]["blocks"][block["id"]]["metric"]
            raw=plan["metrics"][mid]
            terms=raw.get("filters",[])
            if terms:
                declared[mid]=[{k:t[k] for k in ("field","op","value") if k in t} for t in terms]
    return {mid:declared[mid] for mid in sorted(declared)}
