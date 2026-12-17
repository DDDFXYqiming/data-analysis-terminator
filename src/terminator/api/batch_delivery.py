"""On-device scoped batch reports. An explicit profile allowlist is required; nothing is sent."""
from __future__ import annotations

import hashlib
from io import BytesIO
from copy import deepcopy
import json
from math import isfinite
import re
import time

import duckdb
from contextlib import closing, contextmanager
from dataclasses import dataclass, replace
from datetime import datetime, timezone
from html import escape
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Lock
from uuid import uuid4

from fastapi import APIRouter, HTTPException, Query
from fastapi.responses import FileResponse, Response
from zipfile import ZIP_STORED, ZipFile
from pydantic import BaseModel, ConfigDict, Field

from terminator.analysis.portable.definition import AnalysisSpec, Measure, TEXT
from terminator.analysis.portable.duckdb import execute
from terminator.analysis.portable.query import bind
from terminator.api.batch_naming import names
from terminator.api.batch_jobs import Busy, Runner, dump, lease, read_batch, reconcile
from terminator.api.batch_receipt import signature, basis
from terminator.api.batch_reference import (MIN_ROWS, approved_options, compare_policy, publication_stamp,
                                            reference_catalog, safe_rows)
from terminator.api.batch_summary import (MAX_FACTS, MAX_SUMMARIES, SUMMARY_KIND, SummaryBlocked,
                                          render_summary, selected_facts, service, summary_allowed)
from terminator.business_rules import observed_rules, operating_day_basis, period_of, ranking_overlay, ranking_table, rule_revision, rule_state_revision
from terminator.config.profile import read_profile
from terminator.data import dataset
from terminator.data.source import local
from terminator.logger import get_logger

logger = get_logger(__name__)
_ID = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9_-]{0,47}$")
_BATCH = re.compile(r"^[a-f0-9]{32}$")
MAX_ORGANIZATIONS = 384
MAX_OUTPUTS = 384
MAX_DETAIL_GROUPS = 10_000
MAX_BATCH_ROWS = 50_000
SUMMARY_FORMAT = "text/html; charset=utf-8"
PREVIEW_ROWS = 16
FORMAT = {"html":"text/html; charset=utf-8",
          "docx":"application/vnd.openxmlformats-officedocument.wordprocessingml.document",
          "xlsx":"application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"}


class Selection(BaseModel):
    model_config = ConfigDict(extra="forbid",strict=True)
    roles: list[str] = Field(max_length=16)
    scope: list[str] = Field(max_length=MAX_ORGANIZATIONS)
    blocks: dict[str,list[str]] = Field(default_factory=dict,max_length=16)
    tone: dict[str,str] = Field(default_factory=dict,max_length=16)
    formats: dict[str,list[str]] = Field(default_factory=dict,max_length=16)
    names: dict[str,str] = Field(default_factory=dict,max_length=16)
    display: dict[str,str] = Field(default_factory=dict,max_length=16)
    references: dict[str,str] = Field(default_factory=dict,max_length=16)
    summary_roles: list[str] = Field(default_factory=list,max_length=16)


class Confirmation(BaseModel):
    model_config=ConfigDict(extra="forbid",strict=True)
    token: str = Field(pattern=r"^[a-f0-9]{32}$")
    background: bool=False


class RetryFormats(BaseModel):
    model_config=ConfigDict(extra="forbid",strict=True)
    entry: str | None=Field(None,max_length=98)
    format: str | None=Field(None,max_length=7)


@dataclass
class Draft:
    snapshot: dataset.Snapshot
    config: str
    selection: Selection
    plan: list[dict]
    expires: float
    period: str
    basis: dict
    authorized: dict
    rules: str = ""
    archive: str = ""


def _id(raw):
    if not isinstance(raw,str) or not _ID.fullmatch(raw):
        raise ValueError("接收对象、版本和指标需有稳定标识")
    return raw


def _title(raw, default):
    if not isinstance(raw,str):
        return default
    title=raw.strip()
    if not title or len(title)>96 or any(ord(c)<32 for c in title):
        raise ValueError("名称需为 1–96 个字符且不能含控制字符")
    return title


def _records(raw,n,message):
    if not isinstance(raw,list) or not raw or len(raw)>n or any(not isinstance(x,dict) for x in raw):
        raise ValueError(message)
    result={}
    for x in raw:
        mid=_id(x.get("id"))
        if mid in result:
            raise ValueError(f"稳定标识重复：{mid}")
        result[mid]=x
    return result


def _formatted(value, measure):
    if value is None:
        return "无可核实数值"
    precision=measure.get("precision",0)
    unit=measure.get("unit","")
    return f"{value:.{precision}f}{unit}" if isinstance(value,(int,float)) else str(value)


def _spec(raw, *, detail=False):
    if raw.get("module")!="aggregate" or raw.get("inputs"):
        raise ValueError("批量工作区只接受使用当前数据范围的通用聚合指标；不复用模型、外部查询或缓存明细")
    keys=set(AnalysisSpec.model_fields)
    spec=AnalysisSpec.model_validate({k:v for k,v in raw.items() if k in keys})
    limit=MAX_DETAIL_GROUPS if detail else 250
    if spec.limit is None or spec.limit>limit:
        spec=spec.model_copy(update={"limit":limit})
    return spec


def _stamp(cfg):
    return hashlib.sha256(json.dumps({"data":cfg["data"],"metrics":cfg["metrics"],"report":cfg["report"]},
                                    sort_keys=True,default=str,ensure_ascii=False).encode()).hexdigest()


def config(cfg):
    d=cfg.get("data",{})
    opts=d.get("batch_delivery")
    if opts is None:
        return None
    if not local(d) or not isinstance(opts,dict):
        raise ValueError("批量工作区当前只对配置了交付白名单的本地 DuckDB 方案开放")
    opts=deepcopy(opts)
    org=_records(opts.get("recipients"),MAX_ORGANIZATIONS,"需先配置获准接收的总部、区域和门店")
    roles=_records(opts.get("roles"),16,"需先配置可交付的角色版本")
    authorized=opts.get("allowed")
    if not isinstance(authorized,list) or any(x not in org for x in authorized):
        raise ValueError("允许生成的接收对象必须属于当前交付白名单")
    allowed_formats=opts.get("formats",["html"])
    if not isinstance(allowed_formats,list) or not allowed_formats or any(f not in FORMAT for f in allowed_formats):
        raise ValueError("交付输出只支持配置中开通的 HTML、Word 或 Excel")
    keys=d.get("field_types",{})
    region_field,store_field=opts.get("region_field"),opts.get("store_field")
    if not isinstance(region_field,str) or not isinstance(store_field,str) or region_field==store_field or any(
        keys.get(x) not in TEXT for x in (region_field,store_field)
    ):
        raise ValueError("需配置不同的区域标识列和门店标识列（文本）")
    metrics={m["id"]:m for m in cfg["metrics"]["metrics"]}
    tops=[]
    for mid,x in org.items():
        x["label"]=_title(x.get("label"),mid)
        kind=x.get("kind")
        if kind=="headquarters":
            tops.append(mid)
            if x.get("parent") or x.get("value") is not None:
                raise ValueError("总部不使用父对象或筛选值")
        elif kind in {"region","store"}:
            if not isinstance(x.get("value"),str) or not x["value"].strip() or len(x["value"])>100:
                raise ValueError("区域、门店需配置数据中实际的稳定组织标识")
            parent=org.get(x.get("parent"),{})
            if parent.get("kind")!=("headquarters" if kind=="region" else "region"):
                raise ValueError("接收对象的层级与上级不一致")
        else:
            raise ValueError("只支持总部、区域、门店三类交付对象")
    if len(tops)!=1:
        raise ValueError("一个交付计划需要一个总部")
    values=[(x["kind"],x.get("parent"),x.get("value")) for x in org.values()]
    if len(set(values))!=len(values):
        raise ValueError("同一上级下的组织标识不能重复")
    for rid,r in roles.items():
        r["label"]=_title(r.get("label"),rid)
        if r.get("kind") not in {"headquarters","region","store"}:
            raise ValueError(f"{rid} 角色没有可核对的组织范围")
        fmts=r.get("formats",["html"])
        if not isinstance(fmts,list) or not fmts or any(f not in allowed_formats for f in fmts):
            raise ValueError(f"{rid} 使用了未开通的输出格式")
        r["formats"]=list(dict.fromkeys(fmts))
        raw_blocks=_records(r.get("blocks"),16,f"{rid} 需配置至少一个可交付的数据块")
        r["blocks"]=raw_blocks
        evidence=r.get("summary_evidence",[])
        if not isinstance(evidence,list) or len(evidence)>MAX_FACTS or any(
            not isinstance(k,str) or k not in raw_blocks or raw_blocks[k].get("type")!="summary" for k in evidence
        ):
            evidence=[]
        r["summary_evidence"]=list(dict.fromkeys(evidence))
        permitted=set(r.get("recipients", authorized))
        if not permitted <= org.keys():
            raise ValueError(f"{rid} 有未知接收对象")
        r["permitted"]=sorted(permitted & set(authorized) & {m for m,o in org.items() if o["kind"]==r["kind"]})
        for bid,b in raw_blocks.items():
            b["label"]=_title(b.get("label"),bid)
            if b.get("type","table") not in {"table","summary","chart"}:
                raise ValueError(f"{rid} / {bid} 不支持该版式")
            if any(key in b and type(b[key]) is not bool for key in ("detail","allow_empty")):
                raise ValueError(f"{rid} / {bid} 的明细或空态设置必须是开关")
            mid=b.get("metric")
            if mid not in metrics:
                continue
            spec=_spec(metrics[mid])
            if (b.get("type")=="summary" and spec.dimensions) or (r.get("summary_only") and (b.get("detail") or spec.dimensions)):
                raise ValueError(f"{rid} / {bid} 不可向简报角色暴露分组或明细")
    references=reference_catalog(opts.get("references",[]),org,metrics)
    return dict(org=org,roles=roles,allowed=set(authorized),region=region_field,store=store_field,metrics=metrics,
                references=references)


def _lineage(org,mid):
    ids=[]
    while mid and mid not in ids:
        ids.append(mid)
        mid=org[mid].get("parent")
    return set(ids)


def _scope(cfg,plan, recipient,start,end):
    org=plan["org"]
    ids=_lineage(org,recipient)
    predicates=[]
    for mid in ids:
        node=org[mid]
        if node["kind"] in {"region","store"}:
            key=plan[node["kind"]]
            predicates.append(dict(field=key,op="eq",value=node["value"]))
    visible=[(org[m]["parent"],org[m]["value"]) for m in sorted(plan["allowed"])
             if org[m]["kind"]=="store" and recipient in _lineage(org,m)]
    context=dict(data_profile={**cfg["data"],"row_filters":[*(cfg["data"].get("row_filters") or []),*predicates]},
                 start_date=start,end_date=end)
    return context,visible


@contextmanager
def _authorized_db(snapshot, plan, visible):
    """Exact associated (region,store) authorization via a strict subset view on the locked snapshot."""
    region,store=plan["region"],plan["store"]
    positions={k:f"c{i}" for i,k in enumerate(snapshot.schema)}
    if not visible:
        raise ValueError("此接收对象没有获准的数据覆盖")
    if not {region,store} <= positions.keys():
        raise ValueError("数据版本没有已配置的区域或门店字段")
    marks=",".join("(?,?)" for _ in visible)
    predicate=f"({positions[region]},{positions[store]}) IN (VALUES {marks})"
    with TemporaryDirectory(prefix="dat-batch-scope-") as tmp:
        scoped=Path(tmp)/"authorized.duckdb"
        with closing(duckdb.connect(str(scoped),config={"threads":"1"})) as source:
            uri=str(snapshot.path).replace(chr(39),chr(39)*2)
            source.execute(f"ATTACH '{uri}' AS allowed_source (READ_ONLY)")
            source.execute(f"CREATE TABLE records AS SELECT * FROM allowed_source.main.records WHERE {predicate}",
                           [value for pair in visible for value in (plan["org"][pair[0]]["value"],pair[1])])
        yield replace(snapshot,path=scoped)


def _coverage(snapshot,ctx,plan):
    from terminator.analysis.portable.definition import Dimension
    probe=AnalysisSpec(dimensions=[Dimension(key="region_key",field=plan["region"]),Dimension(key="store_key",field=plan["store"])],
                       measures=[Measure(key="records",op="count")],limit=MAX_OUTPUTS+1)
    r=execute(bind(probe,ctx),"batch_coverage",snapshot)
    return r["total"],r["groups"]


def build(cfg, plan, snapshot, picks, start=None,end=None,*,rules=()):
    units=operating_day_basis(cfg["_dir"],cfg["data"]) if rules else None
    role_ids=list(dict.fromkeys(picks.roles)); scope=set(picks.scope)
    opts=set(picks.summary_roles)
    if not opts<=set(role_ids):
        raise ValueError("只能为已选角色开启 AI 摘要")
    if any(r not in plan["roles"] for r in role_ids) or not scope <= plan["allowed"]:
        raise ValueError("接收对象或角色已失效或无权生成，请重新选择")
    if any(set(p)-set(role_ids) for p in (picks.blocks,picks.tone,picks.formats,picks.names,picks.display,picks.references)):
        raise ValueError("只能修改已选角色的内容与文风")
    total=sum(bool(scope.intersection(_lineage(plan["org"],oid))) for rid in role_ids for oid in plan["roles"][rid]["permitted"])
    if total>MAX_OUTPUTS:
        raise ValueError(f"一批最多 {MAX_OUTPUTS} 份，请缩小范围后重新核对")
    receipts=[]
    scoped_rows=0
    by_object={}
    ranked={}
    for rid in role_ids:
        role=plan["roles"][rid]
        blocks=picks.blocks.get(rid,list(role["blocks"]))
        if not set(blocks)<=role["blocks"].keys():
            raise ValueError("该版本的内容范围已变化，请重新核对")
        tone=picks.tone.get(rid,"brief" if role.get("summary_only") else "explain")
        if tone not in {"brief","explain"}:
            raise ValueError("不支持所选文风")
        title_problem=None
        try:
            display=_title(picks.display.get(rid,role["label"]),role["label"])
        except ValueError as exc:
            display=role["label"]
            title_problem=str(exc)
        formats=list(dict.fromkeys(picks.formats.get(rid,role["formats"])))
        format_problem=None
        if not formats or not set(formats)<=set(role["formats"]):
            format_problem="请选择至少一种该角色获准的输出格式"
            formats=[]
        for oid in role["permitted"]:
            if not scope.intersection(_lineage(plan["org"],oid)):
                continue
            obj=plan["org"][oid]
            entry=dict(id=f"{rid}--{oid}",role=display,roleId=rid,recipient=obj["label"],objectId=oid,
                       recipientPath=[plan["org"][x]["label"] for x in sorted(_lineage(plan["org"],oid),key=lambda x:["headquarters","region","store"].index(plan["org"][x]["kind"]))],
                       formats=formats,tone=tone,blocks=[],coverage=0,rows=0,problems=[x for x in (title_problem,format_problem) if x])
            if not blocks:
                entry["problems"].append("该版本没有选择内容")
            ranked[entry["id"]]=len(ranked)
            by_object.setdefault(oid,[]).append((entry,role,blocks))

    for oid,versions in by_object.items():
        try:
            ctx,visible=_scope(cfg,plan,oid,start,end)
            with _authorized_db(snapshot,plan,visible) as locked:
                number,covered=_coverage(locked,ctx,plan)
                rule_views={}
                confirmed_period=period_of(cfg["data"],start,end)
                logger.info("batch scope recipient=%s snapshot=%d authorized_rows=%d coverage=%d cache=none",
                            oid,snapshot.version,number,covered)
                for entry,role,blocks in versions:
                    entry["rows"],entry["coverage"]=number,covered
                    if not entry["rows"]:
                        entry["problems"].append("当前期间没有获准的真实数据")
                    for k in dict.fromkeys(blocks):
                        b=role["blocks"][k]
                        try:
                            if b.get("metric") not in plan["metrics"]:
                                raise ValueError("缺少必要指标定义")
                            spec=_spec(plan["metrics"][b["metric"]],detail=b.get("detail",False))
                            if b.get("type","table")=="chart" and not (len(spec.dimensions)==1 and len(spec.measures)==1):
                                raise ValueError("图表只支持单分类和单数值指标")
                            bound=bind(spec,ctx)
                            value=execute(bound,b["metric"],locked)
                            presentation=None
                            if rules and b.get("type","table")=="table" and not b.get("detail",False):
                                if b["metric"] not in rule_views:
                                    rule_views[b["metric"]]=ranking_overlay(bound,b["metric"],confirmed_period,rules,
                                                                             lambda q,m:execute(q,m,locked),units=units)
                                if overlay:=rule_views[b["metric"]]:
                                    presentation=ranking_table({**value,"businessRanking":overlay},{"rows":"items"})
                            if not value["complete"]:
                                raise ValueError("结果超出该版展示范围，不能用截断结果交付")
                            if scoped_rows+len(value["items"])>MAX_BATCH_ROWS:
                                raise ValueError("本批输出超过 50,000 行，请缩小范围，不生成部分结果")
                            scoped_rows+=len(value["items"])
                            measures={m.key:m.model_dump() for m in spec.measures}
                            columns=[(col["key"],value["labels"][col["key"]]) for col in value["columns"]]
                            shown=value["items"]
                            if presentation:
                                shown=presentation["rows"]
                                columns=[("rule_rank","正式名次"),*columns]
                                recorded_rules=entry.setdefault("businessRules",{})
                                recorded_rules[b["metric"]]=dict(version=overlay["rule_version"],note=presentation["note"])
                            table=[[(_formatted(row[key],measures[key]) if key in measures else str(row[key] if row[key] is not None else "未标注"))
                                    for key,_ in columns] for row in shown]
                            if not table and not b.get("allow_empty"):
                                raise ValueError("真实指标结果为空")
                            if not table:
                                table=[["当前范围无此类记录", *(["—"]*(len(columns)-1))]]
                            entry["blocks"].append(dict(id=k,label=b["label"],kind=b.get("type","table"),headers=[x[1] for x in columns],rows=table,rawRows=[[row[key] for key,_ in columns] for row in shown],
                                numberFormats=[measures.get(key) for key,_ in columns], values=[row[spec.measures[0].key] for row in value["items"]] if b.get("type")=="chart" else []))
                        except ValueError as exc:
                            entry["problems"].append(f"{b['label']}：{exc}")
                    if rid_ref:=picks.references.get(entry["roleId"]):
                        attach_reference(cfg,plan,entry,rid_ref,ctx,locked)
        except ValueError as exc:
            for entry,_,_ in versions:
                entry["problems"].append(str(exc))
        receipts.extend(entry for entry,_,_ in versions)
    receipts.sort(key=lambda entry:ranked[entry["id"]])
    names(receipts,_month(cfg),picks.names)
    recipients=[e for e in receipts if e["roleId"] in opts]
    if 0<len(recipients)<=MAX_SUMMARIES:
        client,provider=service()
        for entry in recipients:
            role=plan["roles"][entry["roleId"]]
            approved=role["summary_evidence"]
            facts=selected_facts(entry,approved)
            empty_reason=("该角色未获准调用模型生成摘要" if not approved else
                          "本对象没有足够的获准标量依据" if not facts else None)
            entry["summaryPlan"]={"facts":facts,"audience":role["kind"],"provider":provider,
                                  "fileName":"ai-summary-"+uuid4().hex+".html","emptyReason":empty_reason}
            entry["summaryPreview"]={"labels":[f["label"] for f in facts],"ready":bool(facts and client.is_available),
                                     "note":empty_reason}
    return receipts


def attach_reference(cfg,plan,entry,ref_id,ctx,snapshot):
    if ctx.get("start_date") or ctx.get("end_date"):
        entry["comparisonNote"]="本次额外时间筛选与固定总部参照不可比"
        return
    ref,reason=compare_policy(cfg,plan,entry,ref_id,snapshot.version)
    if ref is None:
        entry["comparisonNote"]=reason
        return
    metric=_spec(plan["metrics"][ref.metric])
    measure=metric.measures[0]
    sample_key="reference_sample_count" if measure.key!="reference_sample_count" else "reference_nonnull_count"
    measured=metric.model_copy(update={"measures":[measure,Measure(key=sample_key,field=ref.field,op="count")]})
    try:
        res=execute(bind(measured,ctx),"batch_reference_local",snapshot)["items"]
        value=res[0][measure.key] if res else None
    except (ValueError,RuntimeError):
        entry["comparisonNote"]="本区同口径数据暂无法核实"
        return
    if not res or res[0][sample_key]<MIN_ROWS or type(value) not in (float,int) or not isfinite(value) or not 0<=value<=100:
        entry["comparisonNote"]="本区有效样本不足或比例无效，不提供对标"
        return
    entry["comparison"]={"company":f"{ref.value:.{ref.precision}f}%","local":f"{value:.{ref.precision}f}%","period":ref.period,
                         "companyValue":ref.value,"localValue":value,"precision":ref.precision}
    entry["referenceGrant"]={"id":ref.id,"seal":publication_stamp(ref)}
    logger.info("batch reference matched metric=%s receiver=%s period=%s version=%d",
                ref.metric,entry["objectId"],ref.period,snapshot.version)


def access_proof(e):
    proof={k:e[k] for k in ("id","roleId","objectId","formats")}
    proof["blocks"]=[{"id":b["id"]} for b in e["blocks"]]
    if e.get("referenceGrant"):
        proof["referenceGrant"]=e["referenceGrant"]
    if e.get("summaryPlan"):
        proof["summaryGrant"]={"blocks":[f["block"] for f in e["summaryPlan"]["facts"]]}
    return proof


def _caption(entry, period, version):
    scope=" / ".join(entry["recipientPath"])
    middle=f"{period} · 本地数据 v{version} · {entry['coverage']} 家门店 · {entry['rows']} 条获准记录"
    rule_notes=[v["note"] for v in entry.get("businessRules",{}).values()]
    return " · ".join([scope,middle,*rule_notes])


def _cell(s):
    return escape(str(s))


def _chart(block):
    pairs=[(row[0],value) for row,value in list(zip(block["rows"],block["values"],strict=True))[:24] if value is not None]
    q=max((abs(v) for _,v in pairs),default=0) or 1
    rects=[]
    for j,(lab,val) in enumerate(pairs):
        width=abs(val)/q*190
        y=16+j*23
        rects.append(f'<text x="4" y="{y}">{_cell(lab[:16])}</text>'
                     f'<rect x="{320-width if val<0 else 320:.1f}" y="{y-12}" width="{width:.1f}" height="14" fill="#2a62a5"/>'
                     f'<text x="526" y="{y}">{_cell(val)}</text>')
    return f'<svg width="600" viewBox="0 0 600 {max(30,len(pairs)*23)}" aria-hidden="true">'+"".join(rects)+"</svg>"


def _render_html(entry,period,version,path):
    h=[f'<h1>{_cell(entry["role"])}</h1><p>{_cell(_caption(entry,period,version))}</p>']
    if entry["tone"]=="explain":
        h.append("<p>以下数据按本版本获准范围重新核算，未纳入范围外记录。</p>")
    for i,b in enumerate(entry["blocks"],1):
        h.append(f'<section id="part-{i}"><h2>{i}. {_cell(b["label"])}</h2>')
        if b["kind"]=="chart":
            h.append(_chart(b))
        h.append('<table><thead><tr>'+"".join(f"<th>{_cell(c)}</th>" for c in b["headers"])+"</tr></thead><tbody>")
        h.extend("<tr>"+"".join(f"<td>{_cell(c)}</td>" for c in row)+"</tr>" for row in b["rows"])
        h.append("</tbody></table></section>")
    if comparison:=entry.get("comparison"):
        h.append('<section aria-label="授权对标"><h2>授权对标</h2><table><tbody>')
        h.extend("<tr><th>"+_cell(label)+"</th><td>"+_cell(value)+"</td></tr>" for label,value in safe_rows(comparison))
        h.append("</tbody></table></section>")
    elif note:=entry.get("comparisonNote"):
        h.append("<p>对标未使用："+_cell(note)+"</p>")
    style="body{max-width:900px;margin:32px auto;padding:0 20px;font:16px system-ui;color:#192b43}th,td{padding:8px 12px;border:1px solid #d8e0eb}table{border-collapse:collapse}section{margin:20px 0}p{color:#43566e}"
    path.write_text('<!doctype html><html lang="zh-CN"><meta charset="utf-8"><title>'+_cell(entry["role"])+'</title><style>'+style+
                    '</style><body>'+"".join(h)+"</body></html>",encoding="utf-8")


def _render_docx(entry,period,version,path):
    from docx import Document
    d=Document()
    d.add_heading(entry["role"],0)
    d.add_paragraph(_caption(entry,period,version))
    if entry["tone"]=="explain":
        d.add_paragraph("以下数据按获准范围重新核算，未纳入范围外记录。")
    for i,b in enumerate(entry["blocks"],1):
        d.add_heading(f"{i}. {b['label']}",1)
        table=d.add_table(rows=1,cols=len(b["headers"]))
        table.style="Table Grid"
        for c,v in zip(table.rows[0].cells,b["headers"],strict=True):
            c.text=v
        for row in b["rows"]:
            for c,v in zip(table.add_row().cells,row,strict=True):
                c.text=v
    if comparison:=entry.get("comparison"):
        d.add_heading("授权对标",1)
        for label,value in safe_rows(comparison):
            d.add_paragraph(f"{label}：{value}")
    elif note:=entry.get("comparisonNote"):
        d.add_paragraph("对标未使用："+note)
    d.save(path)


def _render_xlsx(entry,period,version,path):
    from openpyxl import Workbook
    workbook=Workbook()
    cover_sheet=workbook.active
    cover_sheet.title="交付范围"
    cover_sheet.append([entry["role"],_caption(entry,period,version)])
    for i,b in enumerate(entry["blocks"],1):
        sheet=workbook.create_sheet(f"内容-{i}")
        sheet.append([b["label"]])
        sheet.append(b["headers"])
        for row in b["rawRows"]:
            sheet.append([value/100 if meta and meta.get("unit")=="%" and type(value) in (int,float) else value
                          for value,meta in zip(row,b["numberFormats"],strict=True)])
            for col,meta in enumerate(b["numberFormats"],1):
                if meta:
                    places=meta["precision"]
                    sheet.cell(sheet.max_row,col).number_format="0"+("."+"0"*places if places else "")+("%" if meta.get("unit")=="%" else "")
    if comparison:=entry.get("comparison"):
        summary=workbook.create_sheet("授权对标")
        for label,value in safe_rows(comparison):
            summary.append([label,value])
        for index,field in ((1,"localValue"),(2,"companyValue")):
            cell=summary.cell(index,2,comparison[field]/100)
            digits=comparison["precision"]
            cell.number_format="0"+("."+"0"*digits if digits else "")+"%"
    elif note:=entry.get("comparisonNote"):
        cover_sheet.append(["对标未使用",note])
    for sheet in workbook:
        for row in sheet:
            for c in row:
                if c.data_type=="f":
                    c.data_type="s"
    workbook.save(path)


def _plan_view(entries, summary_roles):
    requested=sum(e["roleId"] in summary_roles for e in entries)
    over_limit=requested>MAX_SUMMARIES
    problems=sum(len(x["problems"]) for x in entries)
    public=[dict(e,blocks=[dict(b,rows=b["rows"][:PREVIEW_ROWS],values=b["values"][:PREVIEW_ROWS],rowCount=len(b["rows"]))
                           for b in e["blocks"]]) for e in entries]
    for entry in public:
        entry.pop("referenceGrant",None)
        entry.pop("summaryPlan",None)
        if comparison:=entry.get("comparison"):
            entry["comparison"]={k:comparison[k] for k in ("company","local","period")}
        for block in entry["blocks"]:
            block.pop("rawRows",None)
            block.pop("numberFormats",None)
    return dict(entries=public,count=len(entries),recipientCount=len({x["objectId"] for x in entries}),
                fileCount=sum(len(x["formats"]) for x in entries), blockers=problems+int(not entries)+int(over_limit),
                summary=dict(requested=requested, planned=sum("summaryPlan" in e for e in entries),
                             limit=MAX_SUMMARIES, overLimit=over_limit),
                message="当前范围没有所选版本。请选择对应组织版本或扩大范围。" if not entries else None)


def _month(cfg):
    value=str(cfg["data"].get("target_month") or "").strip()
    return value if re.fullmatch(r"\d{4}-?\d{2}",value) else "当前方案全部期间"


def _workbook_html(path, note, limit=40):
    from openpyxl import load_workbook
    work=load_workbook(path,read_only=True,data_only=True)
    try:
        ht=["<!doctype html><html lang=zh-CN><meta charset=utf-8><title>Excel 台账预览</title>",
            "<style>body{font:14px system-ui}th,td{padding:6px 10px;border:1px solid #d8e0eb}table{border-collapse:collapse}</style>",
            f"<p>Excel 工作表 · {_cell(note)}</p>"]
        for sheet in work:
            if sheet.sheet_state!="visible":
                continue
            ht.append(f"<h3>{_cell(sheet.title)}</h3><table>")
            for row in sheet.iter_rows(max_row=min(sheet.max_row or limit,limit)):
                cells=[f"{c.value:.2%}" if type(c.value) in (int,float) and "%" in c.number_format
                       else ("" if c.value is None else c.value) for c in row]
                ht.append("<tr>"+"".join(f"<td>{_cell(c)}</td>" for c in cells)+"</tr>")
            ht.append("</table>")
        return "".join(ht).encode()
    finally:
        work.close()


class PackageConfirmation(BaseModel):
    token: str = Field(pattern=r"^[0-9a-f]{64}$")
    organization: str | None = None


def batch_router(profiles: Path, output: Path, *, archive_check=None):
    router=APIRouter(prefix="/api/batch-reports")
    guard=Lock()
    drafts={}
    runner=Runner()
    renders={"html":_render_html,"docx":_render_docx,"xlsx":_render_xlsx}
    if archive_check is None:
        from terminator.api.report_delivery_routes import ArchiveBatchAuthorization

        archive_check=ArchiveBatchAuthorization()

    def check_archive(target,cfg,expected):
        if archive_check(target,cfg)!=expected:
            raise HTTPException(409,"本期正式复查依据已变化，请重新核对批量交付")

    def load(name):
        try:
            target=profiles.resolve()/_id(name)
            if not target.is_dir() or target.resolve()!=target:
                raise HTTPException(404,"批量报告方案不存在")
            cfg=read_profile(str(target))
            return target,cfg,config(cfg)
        except ValueError as exc:
            raise HTTPException(400,str(exc)) from exc

    @router.get("/{name}")
    def get_options(name: str):
        target,cfg,defined=load(name)
        prefix=dict(title=cfg["report"].get("title") or name,period=_month(cfg))
        if defined is None:
            return dict(prefix,ready=False,reason="当前方案未配置获准的批量接收对象和角色，仍可照常生成单份。",recipients=[],roles=[])
        active=dataset.versions(target,cfg["data"])
        return dict(prefix,ready=bool(active and active[0].rows),version=active[0].version if active else None,
                    reason=None if active and active[0].rows else "没有已导入的真实本地数据，请先从当前方案导入。",
                    recipients=[dict(id=oid,label=r["label"],kind=r["kind"],parent=defined["org"].get(r.get("parent"),{}).get("label"))
                                for oid,r in defined["org"].items() if oid in defined["allowed"]],
                    roles=[dict(id=rid,label=r["label"],formats=r["formats"],kind=r["kind"],
                                references=approved_options(defined,rid),summaryEnabled=bool(r["summary_evidence"]),blocks=[dict(id=bid,label=b["label"],kind=b.get("type","table")) for bid,b in r["blocks"].items()])
                           for rid,r in defined["roles"].items() if r["permitted"]])

    @router.post("/{name}/review")
    def review(name: str, picks: Selection):
        target,cfg,defined=load(name)
        if defined is None:
            raise HTTPException(403,"此方案没有批量授权")
        try:
            publication=archive_check(target,cfg)
            active=dataset.current(target,cfg["data"])
            rules=[s for s in observed_rules(target) if s.purpose=="ranking"]
            rule_stamp=rule_state_revision(target,rules)
            entries=build(cfg,defined,active,picks,rules=rules)
            if rule_revision(target,"ranking")!=rule_stamp:
                raise HTTPException(409,"核对过程中业务规则已变化，请重新核对")
            check_archive(target,cfg,publication)
        except (ValueError,RuntimeError) as exc:
            raise HTTPException(400,str(exc)) from exc
        view=_plan_view(entries,set(picks.summary_roles))
        if view["blockers"]:
            return view
        token=uuid4().hex
        now=time.monotonic()
        with guard:
            for key,d in list(drafts.items()):
                if d.expires<=now:
                    drafts.pop(key,None)
            if len(drafts)>=12:
                raise HTTPException(429,"核对记录过多，请稍后再试。")
            locked_basis=basis(cfg,defined,entries)
            if rule_versions:=sorted({v["version"] for e in entries for v in e.get("businessRules",{}).values()}):
                locked_basis["businessRuleVersions"]=rule_versions
            authorized={e["id"]:signature(cfg,defined,e,_lineage,_scope) for e in entries}
            if not all(authorized.values()):
                raise HTTPException(409,"有交付项缺少可确认的范围，请检查配置")
            drafts[(name,token)]=Draft(active,_stamp(cfg),picks,entries,now+480,_month(cfg),locked_basis,authorized,rule_stamp,publication)
        return dict(view,token=token,version=active.version,period=_month(cfg),basis=locked_basis)

    @router.get("/{name}/preview/{token}/{entry_id}/{kind}")
    def preview(name: str, token: str, entry_id: str, kind: str):
        target,cfg,defined=load(name)
        if defined is None or not _BATCH.fullmatch(token) or kind not in renders:
            raise HTTPException(404,"这个交付项没有可查看的分项预览")
        with guard:
            draft=drafts.get((name,token))
        if draft is None or draft.expires<=time.monotonic():
            raise HTTPException(409,"清单已经过期或使用，请重新预览")
        if _stamp(cfg)!=draft.config or dataset.current(target,cfg["data"])!=draft.snapshot or rule_revision(target,"ranking")!=draft.rules:
            raise HTTPException(409,"数据或规则已变化，请重新核对后再预览")
        check_archive(target,cfg,draft.archive)
        proof=next((e for e in draft.plan if e["id"]==entry_id and kind in e["formats"]),None)
        if not proof or signature(cfg,defined,proof,_lineage,_scope)!=draft.authorized[entry_id]:
            raise HTTPException(404,"此版本或格式不在本次授权范围")
        subset=deepcopy(proof)
        for block in subset["blocks"]:
            for k in ("rows","rawRows","values"):
                block[k]=block[k][:40]
        headers={"Cache-Control":"no-store","X-Content-Type-Options":"nosniff",
                 "Content-Security-Policy":"default-src 'none'; style-src 'unsafe-inline'; sandbox"}
        with TemporaryDirectory(prefix="dat-batch-preview-") as tmp:
            rendered=Path(tmp)/("preview."+kind)
            renders[kind](subset,draft.period,draft.snapshot.version,rendered)
            current=read_profile(str(target))
            if (_stamp(current)!=draft.config or dataset.current(target,current["data"])!=draft.snapshot
                or rule_revision(target,"ranking")!=draft.rules
                or signature(current,config(current),proof,_lineage,_scope)!=draft.authorized[entry_id]):
                raise HTTPException(409,"生成预览时数据或权限已变化，请重新核对")
            check_archive(target,current,draft.archive)
            if kind=="xlsx":
                return Response(_workbook_html(rendered,"仅预览，未生成正式文件"),media_type=FORMAT["html"],headers=headers)
            return Response(rendered.read_bytes(),media_type=FORMAT[kind],headers=headers)

    def async_manifest(batch,draft):
        access={e["id"]:access_proof(e) for e in draft.plan}
        entries=[{k:e[k] for k in ("id","role","recipient","objectId","rows","coverage")} |
                  {"formats":[{"format":fmt["format"],"status":"queued","attempts":0} for fmt in e["fileNames"]]
                             +([{"format":SUMMARY_KIND,"status":"queued","attempts":0}] if e.get("summaryPlan") else [])}
                  for e in draft.plan]
        return reconcile(dict(batch=batch,version=draft.snapshot.version,period=draft.period,basis=draft.basis,
                              createdAt=datetime.now(timezone.utc).isoformat(),selection=draft.selection.model_dump(),
                              entries=entries,files=[],access=access,authorized=draft.authorized,stamp=draft.config,
                              job=True))

    def access_stamp(name):
        target=profiles.resolve()/_id(name)
        if target.resolve()!=target:
            return None
        parts=[]
        for part in ("data","metrics","report"):
            paths=[target/f"{part}.{ext}" for ext in ("yaml","yml","json")]
            selected=next((p for p in paths if p.is_file()),None)
            if selected is None:
                return None
            parts.append((selected.name,hashlib.sha256(selected.read_bytes()).hexdigest()))
        return tuple(parts)

    def authorized_now(name,raw,row,policy=None,kind=None):
        try:
            key=access_stamp(name) if policy is not None else None
            if key is not None and policy.get("key")==key:
                cfg,plan=policy["parsed"]
            else:
                _,cfg,plan=load(name)
                if key is not None:
                    if key!=access_stamp(name):
                        return False
                    policy.update(key=key,parsed=(cfg,plan))
        except (HTTPException,OSError):
            return False
        identity=row["id"]
        approved=raw["authorized"].get(identity)
        access=raw["access"][identity]
        if kind==SUMMARY_KIND and not (plan and summary_allowed(plan["roles"].get(access["roleId"]),access.get("summaryGrant"))):
            return False
        return bool(approved and signature(cfg,plan,access,_lineage,_scope)==approved)

    def work(name,folder,raw,recipe):
        meta=folder/"manifest.json"
        batch=raw["batch"]
        policy={}
        for row in raw["entries"]:
            entry=recipe[row["id"]]
            names={f["format"]:f["name"] for f in entry["fileNames"]}
            if entry.get("summaryPlan"):
                names[SUMMARY_KIND]=entry["summaryPlan"]["fileName"]
            for slot in row["formats"]:
                if slot["status"]!="queued":
                    continue
                kind=slot["format"]
                slot.update(status="running",attempts=slot["attempts"]+1,startedAt=datetime.now(timezone.utc).isoformat())
                slot.pop("reason",None)
                log=dict(number=slot["attempts"],startedAt=slot["startedAt"],status="running")
                slot.setdefault("attemptLog",[]).append(log)
                dump(meta,reconcile(raw))
                logger.info("batch job batch=%s item=%s format=%s attempt=%d",batch,row["id"],kind,slot["attempts"])
                destination=folder/names[kind]
                if kind==SUMMARY_KIND and not entry["summaryPlan"]["facts"]:
                    slot.update(status="failed",reason=entry["summaryPlan"]["emptyReason"] or "缺少获准依据")
                elif not authorized_now(name,raw,row,policy,kind):
                    slot.update(status="revoked",reason="当前授权已撤回，未生成该格式")
                else:
                    try:
                        with TemporaryDirectory(prefix=".render-",dir=folder) as temp:
                            temp_file=Path(temp)/destination.name
                            if kind==SUMMARY_KIND:
                                render_summary(entry,raw["period"],raw["version"],temp_file)
                            else:
                                renders[kind](entry,raw["period"],raw["version"],temp_file)
                            if authorized_now(name,raw,row,policy,kind):
                                # Only formats without a successful manifest entry are rendered.
                                temp_file.replace(destination)
                                raw["files"].append(dict(name=destination.name,format=kind,recipient=row["recipient"],
                                                          role=row["role"],objectId=row["objectId"],entryId=row["id"]))
                                slot.update(status="done")
                            else:
                                slot.update(status="revoked",reason="生成时授权已撤回，未提供文件")
                    except SummaryBlocked as exc:
                        slot.update(status="failed",reason=str(exc))
                        logger.warning("batch summary unavailable batch=%s item=%s attempt=%d",batch,row["id"],slot["attempts"])
                    except (OSError,RuntimeError,ValueError):
                        slot.update(status="failed",reason="该格式生成失败；可按原批规则重试")
                        logger.warning("batch job failed batch=%s item=%s format=%s",batch,row["id"],kind,exc_info=True)
                slot["finishedAt"]=datetime.now(timezone.utc).isoformat()
                log.update(status=slot["status"],finishedAt=slot["finishedAt"])
                if slot.get("reason"):
                    log["reason"]=slot["reason"]
                dump(meta,reconcile(raw))
        logger.info("batch job settled batch=%s reports=%d",batch,len(raw["entries"]))

    def submit_first(name,folder,batch,draft):
        folder.mkdir(mode=0o700,parents=True,exist_ok=False)
        recipe={e["id"]:e for e in draft.plan}
        ownership=lease(folder)
        ownership.__enter__()
        try:
            raw=async_manifest(batch,draft)
            dump(folder/".render-recipe.json",recipe)
            dump(folder/"manifest.json",raw)
            runner.submit_locked(ownership,lambda:work(name,folder,raw,recipe))
        except Exception:
            from shutil import rmtree
            ownership.__exit__(None,None,None)
            rmtree(folder)
            raise
        return {"batch":batch,"period":draft.period,"version":draft.snapshot.version,"phase":"running"}

    @router.post("/{name}/confirm")
    def confirm(name: str, body: Confirmation):
        target,cfg,defined=load(name)
        if defined is None:
            raise HTTPException(403,"此方案的批量授权已撤回")
        with guard:
            draft=drafts.pop((name,body.token),None)
        if draft is None or draft.expires<=time.monotonic():
            raise HTTPException(409,"核对已过期或已使用，请重新检查。")
        active=dataset.current(target,cfg["data"])
        if active!=draft.snapshot or _stamp(cfg)!=draft.config or rule_revision(target,"ranking")!=draft.rules:
            raise HTTPException(409,"数据、定义或范围与确认时不同，请重新核对。")
        check_archive(target,cfg,draft.archive)
        folder=output/name/body.token
        if folder.resolve() != folder.absolute():
            raise HTTPException(409,"输出目录不能使用链接")
        if not body.background and any(e.get("summaryPlan") for e in draft.plan):
            raise HTTPException(409,"隔离摘要须从可独立重试的后台批次启动")
        if body.background:
            try:
                return submit_first(name,folder,body.token,draft)
            except Busy as exc:
                raise HTTPException(429,"批量队列已满，请重新核对后再启动") from exc
        folder.mkdir(parents=True,exist_ok=False)
        lines=[]
        files=[]
        try:
            for entry in draft.plan:
                failed=[]
                for spec in entry["fileNames"]:
                    kind=spec["format"]
                    f=spec["name"]
                    destination=folder/f
                    try:
                        renders[kind](entry,draft.period,active.version,destination)
                    except (OSError,RuntimeError,ValueError):
                        destination.unlink(missing_ok=True)
                        failed.append(dict(format=kind,reason="该格式生成失败"))
                        logger.warning("batch render failed batch=%s item=%s format=%s",body.token,entry["id"],kind,exc_info=True)
                        continue
                    files.append(dict(name=f,format=kind,recipient=entry["recipient"],role=entry["role"],objectId=entry["objectId"],entryId=entry["id"]))
                row=dict(id=entry["id"],objectId=entry["objectId"],recipient=entry["recipient"],role=entry["role"],
                         coverage=entry["coverage"],rows=entry["rows"],status="done")
                if failed:
                    row.update(status="failed" if len(failed)==len(entry["fileNames"]) else "partial",
                               reason="部分或全部格式生成失败，不含失败文件",failed=failed)
                lines.append(row)
                logger.info("batch delivery batch=%s item=%s snapshot=%d authorized_rows=%d coverage=%d result=%s",
                            body.token,entry["id"],active.version,entry["rows"],entry["coverage"],row["status"])
            latest=read_profile(str(target))
            current=config(latest)
            revoked={e["id"] for e in draft.plan
                     if signature(latest,current,e,_lineage,_scope)!=draft.authorized[e["id"]]}
            if revoked:
                for f in files:
                    if f["entryId"] in revoked:
                        (folder/f["name"]).unlink()
                files=[f for f in files if f["entryId"] not in revoked]
                for row in lines:
                    if row["id"] in revoked:
                        row.update(status="revoked",reason="授权已变化，本项未提供文件")
                if not files:
                    raise HTTPException(409,"生成时授权已变更，没有可交付文件")
            access={e["id"]:access_proof(e) for e in draft.plan if e["id"] not in revoked}
            manifest=dict(batch=body.token,version=active.version,period=draft.period,basis=draft.basis,
                          createdAt=datetime.now(timezone.utc).isoformat(),selection=draft.selection.model_dump(),
                          entries=lines,files=files,access=access,authorized=draft.authorized,stamp=draft.config)
            dump(folder/"manifest.json",manifest)
        except Exception:
            from shutil import rmtree
            rmtree(folder)
            raise
        return {k:v for k,v in manifest.items() if k not in {"stamp","access","authorized","selection"}}

    def read_manifest(name, batch, profile=None):
        target,cfg,defined=profile if profile is not None else load(name)
        if defined is None or not _BATCH.fullmatch(batch):
            raise HTTPException(404,"批量文件不存在")
        folder=output/name/batch
        entry_file=folder/"manifest.json"
        try:
            raw=read_batch(entry_file)
        except FileNotFoundError as exc:
            raise HTTPException(404,"批次不存在或已经移除") from exc
        except (OSError,ValueError) as exc:
            raise HTTPException(503,"批次记录暂时无法读取") from exc
        return target,cfg,defined,folder,raw

    def recover_interrupted(folder,raw):
        changed=False
        for row in raw["entries"]:
            for slot in row["formats"]:
                if slot["status"] in {"queued","running"}:
                    slot.update(status="failed",reason="上次服务中断；可从同批失败项恢复")
                    if slot.get("attemptLog") and slot["attemptLog"][-1]["status"]=="running":
                        slot["attemptLog"][-1].update(status="interrupted",reason=slot["reason"],
                                                      finishedAt=datetime.now(timezone.utc).isoformat())
                    changed=True
        if changed:
            dump(folder/"manifest.json",reconcile(raw))
        return raw

    @router.get("/{name}/{batch}/progress")
    def progress(name: str,batch: str,q: str=Query("",max_length=100),status: str="",
                 offset: int=Query(0,ge=0),limit: int=Query(30,ge=1,le=50)):
        profile=load(name)
        _,_,_,folder,raw=read_manifest(name,batch,profile)
        if not raw.get("job"):
            raise HTTPException(404,"旧批次没有可恢复的分项进度")
        if raw["phase"]=="running":
            try:
                with lease(folder):
                    _,_,_,_,raw=read_manifest(name,batch,profile)
                    raw=recover_interrupted(folder,raw)
            except Busy:
                pass
        cfg,defined=profile[1:]
        available=[r for r in raw["entries"] if
                   signature(cfg,defined,raw["access"][r["id"]],_lineage,_scope)==raw["authorized"][r["id"]]]
        if not available:
            raise HTTPException(404,"当前没有可查看的分项")
        counts={k:sum(r["status"]==k for r in available) for k in ("queued","running","done","partial","failed","revoked")}
        by_role={}
        for row in available:
            counter=by_role.setdefault(row["role"],{"total":0,"done":0,"problems":0})
            counter["total"]+=1
            counter["done"]+=row["status"]=="done"
            counter["problems"]+=row["status"] in ("failed","revoked","partial")
        needle=q.strip().casefold()
        filtered=[r for r in available if (not status or status==r["status"] or
                    status=="problems" and r["status"] in ("failed","revoked","partial"))
                   and needle in (r["recipient"]+" "+r["role"]+" "+r["id"]).casefold()]
        return dict(batch=batch,period=raw["period"],version=raw["version"],phase=raw["phase"],counts=counts,
                    total=len(available),selected=len(filtered),roles=by_role,entries=filtered[offset:offset+limit])

    @router.post("/{name}/{batch}/retry")
    def retry_formats(name: str,batch: str,body: RetryFormats):
        _,_,_,folder,raw=read_manifest(name,batch)
        if not raw.get("job") or (body.format and not body.entry):
            raise HTTPException(409,"只能重试已锁定批次的失败格式")
        ownership=lease(folder)
        try:
            ownership.__enter__()
        except Busy as exc:
            raise HTTPException(409,"此批次正在运行，不能重复执行") from exc
        handed_off=False
        try:
            _,_,_,_,raw=read_manifest(name,batch)
            raw=recover_interrupted(folder,raw)
            previous=deepcopy(raw)
            recipe=folder/".render-recipe.json"
            if not recipe.is_file() or recipe.resolve()!=recipe.absolute():
                raise HTTPException(409,"原批次输入不在，不能使用新数据重试")
            try:
                locked=json.loads(recipe.read_text(encoding="utf-8"))
            except (OSError,ValueError) as exc:
                raise HTTPException(409,"原批次输入无法读取，请新建批次") from exc
            count=0
            for row in raw["entries"]:
                if body.entry and body.entry!=row["id"] or not authorized_now(name,raw,row):
                    continue
                for slot in row["formats"]:
                    if slot["status"]!="failed" or body.format and slot["format"]!=body.format:
                        continue
                    if slot["attempts"]>=20 or not authorized_now(name,raw,row,kind=slot["format"]):
                        continue
                    slot.update(status="queued")
                    slot.pop("reason",None)
                    count+=1
            if not count:
                raise HTTPException(409,"没有仍获准且可按原批输入重试的格式，或已达到该格式的尝试上限（20 次）")
            dump(folder/"manifest.json",reconcile(raw))
            try:
                runner.submit_locked(ownership,lambda:work(name,folder,raw,locked))
                handed_off=True
            except Busy as exc:
                dump(folder/"manifest.json",previous)
                raise HTTPException(429,"批量队列已满，请稍后重试") from exc
            return {"batch":batch,"phase":"running","count":count}
        finally:
            if not handed_off:
                ownership.__exit__(None,None,None)

    def permitted(cfg,defined,raw,item):
        if defined is None:
            return False
        if not raw.get("access"):
            return raw["stamp"]==_stamp(cfg) and item["objectId"] in defined["allowed"]
        identity=item["entryId"]
        expected=raw["authorized"].get(identity)
        proof=raw["access"].get(identity)
        if item["format"]==SUMMARY_KIND and not (proof and summary_allowed(defined["roles"].get(proof["roleId"]),proof.get("summaryGrant"))):
            return False
        return bool(proof and expected and signature(cfg,defined,proof,_lineage,_scope)==expected)

    def stored_path(folder,item):
        path=folder/item["name"]
        if path.parent!=folder or not path.is_file() or path.resolve()!=path.absolute():
            return None
        return path

    def exact_item(name,batch,file):
        target,cfg,defined,folder,raw=read_manifest(name,batch)
        item=next((item for item in raw["files"] if item["name"]==file),None)
        if not item:
            raise HTTPException(404,"这份成品不属于指定批次")
        if not permitted(cfg,defined,raw,item):
            raise HTTPException(409,"此文件当前授权已变更，不能从旧批次重新取出")
        path=stored_path(folder,item)
        if path is None:
            raise HTTPException(404,"这份成品文件已缺失，不会改用其他批次的同名文件")
        return target,raw,item,path

    no_store={"Cache-Control":"no-store","X-Content-Type-Options":"nosniff",
              "Content-Security-Policy":"default-src 'none'; style-src 'unsafe-inline'; sandbox"}

    def history_record(name,batch,profile=None):
        _,cfg,defined,folder,raw=read_manifest(name,batch,profile)
        proof=raw.get("access",{})
        complete=bool(proof)
        visible_ids=set()
        permitted_ids=set()
        for identity,access in proof.items():
            seal=raw["authorized"].get(identity)
            if seal and signature(cfg,defined,access,_lineage,_scope)==seal:
                permitted_ids.add(identity)
        if proof:
            visible_ids=set(permitted_ids)
            complete=(len(raw["entries"])==len(permitted_ids))
        files=[]
        for f in raw["files"]:
            if (f["entryId"] in permitted_ids if proof and f["format"]!=SUMMARY_KIND else permitted(cfg,defined,raw,f)):
                visible_ids.add(f["entryId"])
                f={**f,"available":stored_path(folder,f) is not None}
                files.append(f)
        if not visible_ids:
            raise HTTPException(404,"当前无权查看此批次，或不存在获准的交付项")
        entities=[]
        for row in raw["entries"]:
            if row["id"] not in visible_ids:
                continue
            items=[f for f in files if f["entryId"]==row["id"]]
            if any(not f["available"] for f in items):
                row={**row,"status":"missing","reason":"原成品缺失，不会补算或使用后续批次的文件"}
            entities.append(row)
        return dict(batch=batch,version=raw["version"],period=raw["period"],phase=raw.get("phase"),
                    createdAt=raw.get("createdAt") or datetime.fromtimestamp(folder.stat().st_mtime,timezone.utc).isoformat(),
                    entries=entities,files=files,
                    basis=raw.get("basis",{}) if complete else {},
                    selection=raw.get("selection") if complete else None,
                    limited=not complete)

    @router.get("/{name}/history")
    def history(name: str,period: str="",organization: str="",
                offset: int=Query(0,ge=0),limit: int=Query(20,ge=1,le=50)):
        profile=load(name)
        _,_,defined=profile
        folder=output/name
        if defined is None or not folder.is_dir() or folder.resolve()!=folder.absolute():
            return {"items":[],"more":False}
        if organization and organization not in defined["allowed"]:
            raise HTTPException(404,"找不到获准的组织")
        paths=[]
        for child in folder.iterdir():
            manifest=child/"manifest.json"
            if _BATCH.fullmatch(child.name) and manifest.is_file() and manifest.resolve()==manifest.absolute():
                try:
                    paths.append((manifest.stat().st_mtime_ns,child.name))
                except FileNotFoundError:
                    continue
        items=[]
        for _,batch in sorted(paths,reverse=True):
            try:
                result=history_record(name,batch,profile)
            except HTTPException as exc:
                if exc.status_code in {404,503}:
                    continue
                raise
            visible=[e for e in result["entries"] if not organization or organization in _lineage(defined["org"],e["objectId"])]
            if not visible or period.strip() not in result["period"]:
                continue
            versions={e["id"] for e in visible}
            items.append(dict(batch=batch,period=result["period"],version=result["version"],createdAt=result["createdAt"],
                              phase=result["phase"],count=len(visible),files=sum(f["available"] for f in result["files"] if f["entryId"] in versions),
                              limited=result["limited"]))
            if len(items)>offset+limit:
                break
        return {"items":items[offset:offset+limit],"more":len(items)>offset+limit}

    @router.get("/{name}/history/{batch}")
    def history_detail(name: str,batch: str):
        return history_record(name,batch)

    @router.get("/{name}/{batch}/files/{file}")
    def download(name: str,batch: str,file: str,view: bool=False):
        target,raw,item,path=exact_item(name,batch,file)
        if not view:
            return FileResponse(path,filename=item["name"],media_type=FORMAT.get(item["format"],SUMMARY_FORMAT),headers=no_store)
        kind=item["format"]
        try:
            payload=(_workbook_html(path,"正式成品，预览前 40 行；下载可查看完整文件")
                     if kind=="xlsx" else path.read_bytes())
        except Exception as exc:
            logger.warning("batch file preview unavailable batch=%s file=%s",batch,file,exc_info=True)
            raise HTTPException(503,"这份成品目前无法读取，请重试或核对文件") from exc
        latest=read_profile(str(target))
        if not permitted(latest,config(latest),raw,item):
            raise HTTPException(409,"此文件当前授权已变更，不能从旧批次重新取出")
        logger.info("batch file preview batch=%s item=%s format=%s",batch,item["entryId"],kind)
        return Response(payload,media_type=FORMAT.get("html" if kind=="xlsx" else kind,SUMMARY_FORMAT),headers=no_store)

    def pack_plan(name,batch,organization):
        target,cfg,defined,folder,raw=read_manifest(name,batch)
        org=defined["org"]
        if organization is not None and (organization not in defined["allowed"] or organization not in org):
            raise HTTPException(404,"找不到获准的打包组织")
        def within(oid):
            return oid in defined["allowed"] and oid in org and (organization is None or organization in _lineage(org,oid))
        items=[]
        missing=[]
        seen=set()
        for item in raw["files"]:
            oid=item["objectId"]
            if not within(oid):
                continue
            path=stored_path(folder,item)
            if not permitted(cfg,defined,raw,item):
                missing.append({"id":item["entryId"],"label":item["recipient"],"format":item["format"],"reason":"当前授权已改变"})
            elif path is None:
                missing.append({"id":item["entryId"],"label":item["recipient"],"format":item["format"],"reason":"正式文件已缺失"})
            else:
                folded=path.name.casefold()
                if folded in seen:
                    raise HTTPException(409,"打包文件名重复，不能生成含混的压缩包")
                seen.add(folded)
                try:
                    stat=path.stat()
                except OSError as exc:
                    raise HTTPException(409,"打包文件已变化，请重新核对") from exc
                items.append((item,path,stat.st_size,stat.st_mtime_ns))
        for row in raw["entries"]:
            if within(row["objectId"]) and row["status"]!="done":
                if row.get("failed") and row["status"]!="revoked":
                    missing.extend({"id":row["id"],"label":row.get("recipient",org[row["objectId"]]["label"]),**failure} for failure in row["failed"])
                else:
                    missing.append({"id":row["id"],"label":row.get("recipient",org[row["objectId"]]["label"]),"reason":row.get("reason") or "未完成"})
        stamp=hashlib.sha256(json.dumps([batch,organization,[(i["name"],size,mtime) for i,_,size,mtime in items],
                                         missing],ensure_ascii=False,sort_keys=True).encode()).hexdigest()
        return items,{"batch":batch,"organization":organization,"label":org[organization]["label"] if organization else "所有获准组织",
                      "count":len({i["entryId"] for i,_,_,_ in items}),"files":[i["name"] for i,_,_,_ in items],
                      "excluded":missing,"token":stamp,"tooLarge":sum(size for _,_,size,_ in items)>64*1024*1024}

    @router.get("/{name}/{batch}/package")
    def package_plan(name: str,batch: str,organization: str | None=None):
        return pack_plan(name,batch,organization)[1]

    @router.post("/{name}/{batch}/package")
    def package(name: str,batch: str,request: PackageConfirmation):
        items,plan=pack_plan(name,batch,request.organization)
        if plan["token"]!=request.token or not items or plan["tooLarge"]:
            raise HTTPException(409,"文件、范围或权限已变化，或当前范围无法打包，请重新核对")
        archive=BytesIO()
        try:
            with ZipFile(archive,"w",compression=ZIP_STORED) as zf:
                for _,file,size,mtime in items:
                    with file.open("rb") as src:
                        data=src.read(size+1)
                    if len(data)!=size or file.stat().st_mtime_ns!=mtime:
                        raise HTTPException(409,"文件已变化，请重新核对后再打包")
                    zf.writestr(file.name,data)
        except OSError as exc:
            raise HTTPException(409,"文件暂时无法读取，请重新核对") from exc
        if pack_plan(name,batch,request.organization)[1]["token"]!=request.token:
            raise HTTPException(409,"打包期间范围、文件或授权已变化，请重新核对")
        logger.info("batch package batch=%s organization=%s files=%d",batch,request.organization or "all",len(items))
        return Response(archive.getvalue(),media_type="application/zip",
                        headers={**no_store,"Content-Disposition":f'attachment; filename="{batch}.zip"'})

    return router
