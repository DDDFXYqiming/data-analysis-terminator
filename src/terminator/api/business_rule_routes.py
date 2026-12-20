"""Explicit preview and confirm routes for business rules; not a chat tool."""
from __future__ import annotations

from contextlib import closing
from dataclasses import fields
from pathlib import Path
from typing import Literal

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field

from terminator.analysis.portable.definition import AnalysisSpec
from terminator.analysis.portable.duckdb import execute
from terminator.analysis.portable.query import bind
from terminator.api.profile_plan import PROFILE_NAME_RE
from terminator.business_rules import Contract, Mutation, NarrativeTarget, OPERATING_UNIT_REQUIRED, SampleBlock, SampleTarget, RuleConflict, RuleError, RuleStore, approved_rule_scope, disposition, exact_ranking_inputs, fingerprint, operating_day_basis, period_of, proposed_state, scoped_signature
from terminator.business_rule_audit import bind_source, original_source, public_decision, trusted_actor, used_reports
from terminator.business_rule_subtable import picked_sample, registered_blocks, sample_signature, stable_shop_fields
from terminator.business_rule_review import ExceptionCriterion, NarrativeSegment, approved_narrative, store_exception_checks
from terminator.config.profile import ProfileError, read_profile
from terminator.data import dataset
from terminator.data.source import local
from terminator.logger import get_logger

log=get_logger(__name__)


class Target(BaseModel):
    model_config=ConfigDict(extra="forbid",strict=True)
    contract:Contract
    purpose:Literal['ranking','exception']='ranking'
    start:str|None=Field(default=None,pattern=r"^20\d\d-\d\d-\d\d$")
    end:str|None=Field(default=None,pattern=r"^20\d\d-\d\d-\d\d$")


class SourceAnchor(BaseModel):
    model_config=ConfigDict(extra="forbid",strict=True)
    conversation: str = Field(pattern=r"^[A-Za-z0-9._-]{1,120}$")
    marker: str = Field(pattern=r"^[a-f0-9]{32}$")


class Preview(Target):
    mutation:Mutation
    source: SourceAnchor | None = None


class Confirmation(Target):
    token:str=Field(pattern=r"^[A-Za-z0-9_-]{32}$")


class NarrativeSelection(BaseModel):
    model_config=ConfigDict(extra="forbid",strict=True)
    contract:NarrativeTarget


class NarrativePreview(NarrativeSelection):
    mutation:Mutation
    sample:str=Field(default="",max_length=700)


class NarrativeConfirmation(NarrativeSelection):
    token:str=Field(pattern=r"^[A-Za-z0-9_-]{32}$")


class SampleSelection(BaseModel):
    model_config=ConfigDict(extra="forbid",strict=True)
    target:SampleTarget


class SamplePreview(SampleSelection):
    mutation:Mutation


class SampleConfirmation(SampleSelection):
    token:str=Field(pattern=r"^[A-Za-z0-9_-]{32}$")


def business_rule_routes(profiles: Path, directory: Path):
    router=APIRouter(prefix="/api/business-rules")
    store=RuleStore(directory/"business_rules.sqlite3")

    def profile_path(name):
        if not PROFILE_NAME_RE.fullmatch(name):
            raise HTTPException(404,"此方案不可编辑")
        root=profiles.resolve()
        target=root/name
        if not target.is_dir() or target.resolve()!=target:
            raise HTTPException(404,"此方案不可编辑")
        return target

    from terminator.api.shared_threshold_routes import shared_threshold_routes

    router.include_router(shared_threshold_routes(profile_path, store))

    def writable_group(name, names):
        if names==[name]:
            return [name]
        # Only the installation operator can supply cross-profile editing scope.
        # A profile config, report or conversation cannot promote its own scope.
        approved=approved_rule_scope(directory,name)
        if name not in names or any(x!=name and x not in approved for x in names):
            raise HTTPException(403,"无法对未获准编辑的方案应用通用规则")
        return names

    def load_target(name, body):
        path=profile_path(name)
        try:
            profile=read_profile(str(path))
            data=profile["data"]
            if not local(data):
                raise RuleError("请先选使用真实本地台账的方案")
            metric=next((m for m in profile["metrics"]["metrics"] if m["id"]==body.contract.metric and m.get("module")=="aggregate"),None)
            if metric is None:
                raise RuleError("缺少此规则依赖的实际汇总指标")
            spec=AnalysisSpec.model_validate({k:v for k,v in metric.items() if k not in {"id","module","title","desc"}})
            snapshot=dataset.current(path,data)
            query=bind(spec,{"data_profile":data,"start_date":body.start,"end_date":body.end})
            units=operating_day_basis(path,data)
            stamp=scoped_signature(body.contract,query,body.purpose,units)
            period=period_of(data,body.start,body.end)
            basis=fingerprint({"profile":name,"contract":stamp,"data":data,"spec":spec.model_dump(),
                                "version":snapshot.info(),"start":body.start,"end":body.end})
            return stamp,period,basis,snapshot,query,units
        except (ProfileError,ValueError,RuntimeError) as exc:
            raise HTTPException(422,str(exc)) from exc

    @router.get("/{name}/decisions")
    def decisions(name: str, before: int | None = None):
        profile_path(name)
        from terminator.business_rules import is_applicable

        with closing(store.connect()) as db:
            found = []
            for row in db.execute("SELECT * FROM decisions WHERE (profile=? OR scope='general') "
                                  "AND (? IS NULL OR version<?) ORDER BY version DESC", (name, before, before)):
                state = store.decode(row)
                if is_applicable(directory, name, state):
                    record = store.evidence(db, state.version) if state.profile == name else None
                    found.append(public_decision(state, record, viewer=name))
                    if len(found) >= 51:
                        break
        return {"decisions": found[:50], "before": found[49]["version"] if len(found) > 50 else None}

    def decision_record(name: str, version: int):
        profile_path(name)
        from terminator.business_rules import is_applicable

        with closing(store.connect()) as db:
            row = db.execute("SELECT * FROM decisions WHERE version=?", (version,)).fetchone()
            if row is None:
                raise HTTPException(404, "当前方案没有此条规则决定")
            state = store.decode(row)
            if not is_applicable(directory, name, state):
                raise HTTPException(404, "当前方案没有此条规则决定")
            record = store.evidence(db, version) if state.profile == name else None
            previous = RuleStore.active([x for x in store.states(db, state.contract, name) if x.version < state.version],
                                        state.period)
        return state, record, previous

    @router.get("/{name}/decisions/{version}")
    def decision_details(name: str, version: int):
        state, record, previous = decision_record(name, version)
        view = public_decision(state, record, viewer=name)
        view["previous"] = public_decision(previous, None, viewer=name) if previous else None
        return {**view, "reports": used_reports(directory.parent / "outputs", name, version)}

    @router.get("/{name}/decisions/{version}/source")
    def decision_source(name: str, version: int, request: Request):
        state, record, _previous = decision_record(name, version)
        from fastapi.responses import JSONResponse

        response = {"status": "restricted"} if state.profile != name else original_source(
            (record or {}).get("source"), trusted_actor(request))
        return JSONResponse(response,
                            headers={"Cache-Control": "private, no-store"})

    @router.get("/{name}/targets")
    def targets(name: str):
        path=profile_path(name)
        try:
            cfg=read_profile(str(path))
            if not local(cfg["data"]):
                return dict(targets=[],reason="请先选使用真实本地台账的方案",period="")
            snapshot=dataset.current(path,cfg["data"])
        except (ProfileError,ValueError,RuntimeError):
            return dict(targets=[],reason="请先导入可以核对的本期真实台账",period="")
        available=[]
        unit_missing=False
        for m in cfg["metrics"]["metrics"]:
            dims=m.get("dimensions") or []
            measures=m.get("measures") or []
            if m.get("module")!="aggregate" or len(dims)!=1 or not isinstance(dims[0],dict):
                continue
            order=next((x for x in measures if x.get("op")=="distinct" and not x.get("where")),None)
            bounds=[(lo,hi) for lo in measures for hi in measures
                    if lo.get("op")=="min" and hi.get("op")=="max" and lo.get("field")==hi.get("field")
                    and snapshot.schema.get(lo.get("field"))=="integer"]
            if not order or len(bounds)!=1:
                continue
            low,high=bounds[0]
            try:
                contract=Contract(metric=m["id"],shop=dims[0]["key"],orders=order["key"],min_days=low["key"],max_days=high["key"])
                query=Target(contract=contract)
                signature,*_=load_target(name,query)
            except HTTPException as exc:
                unit_missing|=exc.detail==OPERATING_UNIT_REQUIRED
                continue
            except (KeyError,ValueError):
                continue
            permitted=[]
            for other in sorted(approved_rule_scope(directory,name)-{name}):
                try:
                    if load_target(other,query)[0]==signature:
                        permitted.append(other)
                except HTTPException:
                    continue
            available.append(dict(contract=contract,label=m.get("title") or contract.metric,compatible_profiles=permitted))
        return dict(targets=available,period=period_of(cfg["data"]),
                    reason=None if available else OPERATING_UNIT_REQUIRED if unit_missing else "没有同时带门店键、去重订单和整数营业天数上下限的榜单")

    @router.post("/{name}/status")
    def status(name: str, req: Target):
        stamp,period,_,snapshot,_,_=load_target(name,req)
        with closing(store.connect()) as db:
            states=store.states(db,stamp,name)
            active=store.active(states,period)
        safe=lambda a: {f.name:getattr(a,f.name) for f in fields(a) if f.name not in {"profile","targets","contract","target"}}
        return dict(period=period,version=snapshot.version,active=safe(active) if active else None,
                    history=[safe(a) for a in states if a.profile==name])

    @router.post("/{name}/preview")
    def preview(name: str, req: Preview, request: Request):
        stamp,period,basis,snapshot,query,units=load_target(name,req)
        try:
            with closing(store.connect()) as db:
                db.execute("BEGIN")
                states=store.states(db,stamp,name)
                version=store.version(db)
                proposed=proposed_state(name,stamp,req.contract,req.purpose,period,version+1,req.mutation,states)
                records={}
                for target in writable_group(name,list(proposed.targets)):
                    other,other_period,base,snap,q,other_units=load_target(target,req)
                    if other!=stamp:
                        raise HTTPException(422,"存在缺字段或不符合同一统计口径的获准方案，未创建规则")
                    relevant=store.states(db,stamp,target)
                    before=store.active(relevant,other_period)
                    after=store.active([proposed,*relevant],other_period)
                    records[target]=(base,snap,q,before,after,other_period,other_units)
            view={}
            for target,(base,snap,bound,before,after,current_period,target_units) in records.items():
                with closing(dataset.connect(snap.path)) as conn:
                    _,grouped,total=exact_ranking_inputs(req.contract,bound,lambda q,m:execute(q,m,snap,connection=conn),units=target_units)
                ranking=req.purpose=="ranking"
                view[target]={"before":disposition(req.contract,grouped,total,before.threshold if before and ranking else None),
                              "after":disposition(req.contract,grouped,total,after.threshold if after and ranking else None),
                              "dataset_version":snap.version,"overridden":after is not None and after!=proposed and proposed.enabled}
                if after and not ranking:
                    view[target]["alerts"]=[c.model_dump() for c in store_exception_checks(
                        ExceptionCriterion(days_below=after.threshold,orders_above=after.orders_above),
                        req.contract,grouped,total,rule_version=after.version,month=current_period,location="门店排行")]
            origin = bind_source(name, req.source.conversation, req.source.marker, trusted_actor(request)) \
                     if req.source and req.mutation.action == "apply" and req.purpose == "ranking" else None
            token=store.preview(name,stamp,req.contract,req.purpose,period,fingerprint({k:v[0] for k,v in records.items()}),version,req.mutation,source=origin)
            log.info("business rule preview profile=%s period=%s version=%d targets=%d operation=%s",name,period,version,len(records),req.mutation.action)
            return dict(token=token,period=period,rule_version=version,impact=view,
                        **({"sourceLinked": bool(origin)} if req.source else {}))
        except RuleConflict as exc:
            raise HTTPException(409,str(exc)) from exc
        except RuleError as exc:
            raise HTTPException(422,str(exc)) from exc

    @router.post("/{name}/confirm")
    def confirm(name: str, req: Confirmation, request: Request):
        profile_path(name)
        def committed_basis(mutation,states):
            try:
                stamp,period,*_=load_target(name,req)
                proposed=proposed_state(name,stamp,req.contract,req.purpose,period,0,mutation,states)
                return fingerprint({target:load_target(target,req)[2] for target in writable_group(name,list(proposed.targets))})
            except HTTPException as exc:
                if exc.status_code==422 and exc.detail==OPERATING_UNIT_REQUIRED:
                    raise RuleConflict(OPERATING_UNIT_REQUIRED) from exc
                raise
        try:
            state=store.confirm(name,req.token,committed_basis,actor=trusted_actor(request))
        except RuleConflict as exc:
            raise HTTPException(409,str(exc)) from exc
        log.info("business rule confirmed profile=%s period=%s version=%d scope=%s operation=%s",name,state.period,state.version,state.scope,state.operation)
        return dict(version=state.version,scope=state.scope,period=state.period,threshold=state.threshold,enabled=state.enabled,purpose=state.purpose)
    def term_inputs(name,contract):
        path=profile_path(name)
        try:
            cfg=read_profile(str(path))
            ch=cfg["narrative"].get("chapters",{}).get(contract.section)
            if not ch or not ch.get("prompt_path"):
                raise RuleError("请选择此方案确实配置的新摘要；原报告和人工文字不作为目标")
            signature=fingerprint({"purpose":"terminology","section":contract.section})
            period=period_of(cfg["data"])
            basis=fingerprint({"profile":name,"signature":signature,"period":period,"narrative":ch,
                               "template":cfg["report"].get("chapters",[])})
            return signature,period,basis
        except (ProfileError,KeyError,ValueError,TypeError) as exc:
            raise HTTPException(422,str(exc)) from exc

    @router.get("/{name}/terminology/targets")
    def term_targets(name: str):
        path=profile_path(name)
        cfg=read_profile(str(path))
        sections=cfg["narrative"].get("chapters",{})
        titles={c["id"]:c.get("title") or c["id"] for c in cfg["report"].get("chapters",[]) if c.get("id")}
        return dict(period=period_of(cfg["data"]),sections=[dict(id=k,label=titles.get(k,k)) for k,ch in sections.items()
                    if ch.get("prompt_path")])

    @router.post("/{name}/terminology/status")
    def term_status(name: str,req: NarrativeSelection):
        signature,period,_=term_inputs(name,req.contract)
        with closing(store.connect()) as db:
            states=store.states(db,signature,name)
            active=store.active(states,period)
        def safe(r):
            return {f.name:getattr(r,f.name) for f in fields(r) if f.name not in {"profile","targets","contract","target"}}
        return dict(period=period,active=safe(active) if active else None,history=[safe(s) for s in states])

    @router.post("/{name}/terminology/preview")
    def term_preview(name: str, req: NarrativePreview):
        signature,period,basis=term_inputs(name,req.contract)
        with closing(store.connect()) as db:
            db.execute("BEGIN")
            states=store.states(db,signature,name)
            version=store.version(db)
        try:
            proposed=proposed_state(name,signature,req.contract,"terminology",period,version+1,req.mutation,states)
            if proposed.targets!=(name,) or proposed.scope=="general":
                raise RuleError("术语只可用于当前已选摘要，不批量修改其他方案")
            visible=store.active([proposed,*states],period)
            demo=[NarrativeSegment(kind="generated_summary",text=req.sample)]
            after,items=approved_narrative(visible.terminology,section=req.contract.section,segments=demo,
                generated=bool(req.sample.strip()),causal_evidence=False,rule_version=visible.version,period=period) if visible else (demo,[])
            token=store.preview(name,signature,req.contract,"terminology",period,basis,version,req.mutation)
            return dict(token=token,period=period,before=req.sample,after=after[0].text,
                        warnings=[item.detail for item in items],overridden=visible is not None and visible!=proposed and proposed.enabled)
        except RuleConflict as exc:
            raise HTTPException(409,str(exc)) from exc
        except RuleError as exc:
            raise HTTPException(422,str(exc)) from exc

    @router.post("/{name}/terminology/confirm")
    def term_confirm(name: str, req: NarrativeConfirmation, request: Request):
        try:
            state=store.confirm(name,req.token,lambda _mutation,_states:term_inputs(name,req.contract)[2],actor=trusted_actor(request))
        except RuleConflict as exc:
            raise HTTPException(409,str(exc)) from exc
        if state.purpose!="terminology":
            raise HTTPException(409,"这不是术语预览的确认回执")
        log.info("business terminology confirmed profile=%s period=%s version=%d scope=%s",name,state.period,state.version,state.scope)
        return dict(version=state.version,enabled=state.enabled,scope=state.scope)
    def sample_context(name,target,cfg=None):
        path=profile_path(name)
        cfg=cfg or read_profile(str(path))
        block=target.block
        allowed=stable_shop_fields(directory,name)
        if (block.shop_key_field not in allowed or block.metric!=target.ranking.metric
            or not any(sec==block.section and b["business_sample_id"]==block.block_id and b.get("metric")==block.metric
                       for sec,b,_title in registered_blocks(cfg))):
            raise HTTPException(422,"子表登记、指标或已核门店身份有变化，请保存后重新选择")
        _ranking,period,basis,snapshot,query,units=load_target(name,Target(contract=target.ranking))
        if query.spec.dimensions[0].field!=block.shop_key_field:
            raise HTTPException(422,"指标没有使用这张子表核准的门店键")
        signature=sample_signature(target,query,units)
        return signature,period,fingerprint([basis,signature]),snapshot,query,allowed,units

    @router.get("/{name}/sample/targets")
    def sample_targets(name:str):
        cfg=read_profile(str(profile_path(name)))
        choices=registered_blocks(cfg)
        response=dict(period=period_of(cfg["data"]),targets=[])
        if not choices:
            return {**response,"reason":"先从属性面板登记这张普通表并保存方案；重复登记标识不会生效"}
        allowed=stable_shop_fields(directory,name)
        if not allowed:
            return {**response,"reason":"这份方案尚无管理员核准的稳定门店键，不能用显示名称猜测门店身份"}
        availability=targets(name)
        ranked=availability["targets"]
        metrics={m["id"]:m for m in cfg["metrics"]["metrics"]}
        for section,block,title in choices:
            for option in ranked:
                c=option["contract"]
                if c.metric!=block.get("metric"):
                    continue
                field=metrics[c.metric]["dimensions"][0]["field"]
                if field not in allowed:
                    continue
                target=SampleTarget(block=SampleBlock(section=section,block_id=block["business_sample_id"],
                    metric=c.metric,shop_key_field=field),ranking=c)
                response["targets"].append(dict(target=target,label=f"{title} · {block.get('title') or block.get('label') or option['label']} · {target.block.block_id[-8:]}"))
        return {**response,"reason":None if response["targets"] else (availability["reason"] or "尚无同时具备核准门店键与真实营业天数的已登记子表")}

    def sample_status_row(state):
        return None if state is None else {f.name:getattr(state,f.name) for f in fields(state)
                                            if f.name not in {"profile","targets","contract","target"}}

    @router.post("/{name}/sample/status")
    def sample_status(name:str,req:SampleSelection):
        sig,period,*_=sample_context(name,req.target)
        with closing(store.connect()) as db:
            states=store.states(db,sig,name)
        return dict(period=period,active=sample_status_row(store.active(states,period)),
                    history=[sample_status_row(s) for s in states])

    @router.post("/{name}/sample/preview")
    def sample_preview(name:str,req:SamplePreview):
        try:
            sig,period,basis,snap,query,allowed,units=sample_context(name,req.target)
            with closing(store.connect()) as db:
                db.execute("BEGIN")
                states=store.states(db,sig,name)
                version=store.version(db)
            current=store.active(states,period)
            next_state=proposed_state(name,sig,req.target,"sample",period,version+1,req.mutation,states)
            visible=store.active([next_state,*states],period)
            with closing(dataset.connect(snap.path)) as conn:
                run=lambda q,m:execute(q,m,snap,connection=conn)
                def numbers(state):
                    if state:
                        return picked_sample(req.target.block,req.target.block,trustworthy_shop_keys=allowed,
                            contract=req.target.ranking,query=query,execute=run,threshold=state.threshold,units=units)
                    _,_,total=exact_ranking_inputs(req.target.ranking,query,run,units=units)
                    return dict(total_orders=total,subtable_orders=total,excluded_shops=0,unverified_shop_keys=[])
                before,after=map(numbers,(current,visible))
            visible_fields=("total_orders","subtable_orders","excluded_shops")
            def expose(view):
                return {**{key:view[key] for key in visible_fields},"unverified":len(view["unverified_shop_keys"])}
            token=store.preview(name,sig,req.target,"sample",period,basis,version,req.mutation)
            return dict(period=period,token=token,before=expose(before),after=expose(after))
        except RuleConflict as exc:
            raise HTTPException(409,str(exc)) from exc
        except (ProfileError,RuleError) as exc:
            raise HTTPException(422,str(exc)) from exc

    @router.post("/{name}/sample/confirm")
    def sample_confirm(name:str,req:SampleConfirmation,request:Request):
        def current(_mutation,_states):
            try:
                return sample_context(name,req.target)[2]
            except (HTTPException,ProfileError) as exc:
                raise RuleConflict("子表登记、授权或数据有变化，请重新预览") from exc
        try:
            # Check the current registered scope even for an idempotent replay.
            current(None,None)
            state=store.confirm(name,req.token,current,sample=req.target,actor=trusted_actor(request))
        except RuleConflict as exc:
            raise HTTPException(409,str(exc)) from exc
        log.info("business sample rule confirmed profile=%s period=%s version=%d scope=%s",name,state.period,state.version,state.scope)
        return dict(version=state.version,period=state.period,scope=state.scope,enabled=state.enabled)
    return router
