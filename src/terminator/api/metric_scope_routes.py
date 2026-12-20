"""Explicit inspect/confirm flow for report-wide metric scope migration."""
from __future__ import annotations

from copy import deepcopy
from pathlib import Path
from secrets import token_urlsafe
from tempfile import TemporaryDirectory
from threading import Lock
from time import monotonic
from typing import Literal

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from terminator.api import modules, operations, profiles_io
from terminator.api.formal_profile_changes import validate_profile_files
from terminator.api.metric_scope_migration import ID, Plan, definitions, mapping_pairs, observations
from terminator.config.profile import clear_profile_caches, read_profile
from terminator.config.settings import get_settings
from terminator.data import revisions

_TTL = 900
_CAPACITY = 32
_TOKEN = r"^[A-Za-z0-9_-]{24,64}$"


class FieldMapping(BaseModel):
    old: str = Field(min_length=1,max_length=160)
    new: str = Field(min_length=1,max_length=160)


class ScopePreviewRequest(BaseModel):
    revision: str
    old: str
    official: str
    concept: str = Field(min_length=1,max_length=100)
    oldBasis: str = Field(min_length=1,max_length=500)
    officialBasis: str = Field(min_length=1,max_length=500)
    proof: str | None = Field(None,pattern=_TOKEN)
    fields: list[FieldMapping] = Field(default_factory=list,max_length=100)


class ScopeApplyRequest(BaseModel):
    revision: str
    preview: str = Field(pattern=_TOKEN)
    switch: list[str] = Field(default_factory=list,max_length=800)
    keep: list[str] = Field(default_factory=list,max_length=800)


class MetricScopeOption(BaseModel):
    id: str
    label: str


class ScopeRegistration(BaseModel):
    name: str
    old: str
    official: str
    oldBasis: str
    officialBasis: str
    fields: list[FieldMapping]


class ScopeCatalog(BaseModel):
    revision: str
    metrics: list[MetricScopeOption]
    registrations: list[ScopeRegistration]


class ScopeObservedField(BaseModel):
    type: str
    number: int | float | None


class ScopeUse(BaseModel):
    id: str
    area: str
    label: str
    detail: str
    state: Literal["ready","manual","comparison"]
    mayCompare: bool


class ScopePreviewResult(BaseModel):
    preview: str
    proof: str
    oldFields: dict[str, ScopeObservedField]
    officialFields: dict[str, ScopeObservedField]
    uses: list[ScopeUse]


class ScopeApplied(BaseModel):
    revision: str
    switched: int
    kept: int


def replace_parts(target, parts, before):
    """Stage and validate everything first, then replace; roll back on write failure."""
    validate_profile_files(target)
    original, prepared = {}, {}
    with TemporaryDirectory(prefix=".scope-stage-", dir=target) as scratch:
        stage=Path(scratch)
        for part in parts:
            existing=profiles_io._find_part_file(target, part)
            if existing is not None:
                original[part]=(existing,existing.read_bytes())
                (stage/existing.name).write_bytes(original[part][1])
        for filename in profiles_io.write_profile(stage, {"parts":parts}):
            new_path=stage/filename
            part=new_path.stem
            prepared[part]=new_path.read_bytes()
            original.setdefault(part,(target/filename,None))
    def read(path):
        return path.read_bytes() if path.is_file() else None
    def verify():
        for part,(path,raw) in original.items():
            if path.is_symlink() or read(path)!=(prepared[part] if part in replaced else raw):
                raise HTTPException(409,"正式配置已被其他操作改动，未覆盖")
    replaced=[]
    before()
    try:
        for part,new in prepared.items():
            path,_=original[part]
            revisions.atomic_write(path,new,before_replace=verify)
            replaced.append(part)
        verify()
    except BaseException:
        for part in reversed(replaced):
            path,raw=original[part]
            if path.is_symlink() or read(path)!=prepared[part]:
                continue  # Do not overwrite somebody else's new work.
            if raw is None:
                path.unlink()
            else:
                revisions.atomic_write(path,raw)
        raise


def metric_scope_router(profiles_dir: Path, version, can_write=lambda _name: True):
    router=APIRouter(prefix="/api/profiles/{name}/metric-scopes")
    lock=Lock()
    proofs={}
    previews={}

    def target_for(name):
        target=operations.target_for(profiles_dir,name)
        validate_profile_files(target)
        return target

    def purge(cache):
        now=monotonic()
        while cache and (len(cache)>=_CAPACITY or next(iter(cache.values()))[0]+_TTL<now):
            cache.pop(next(iter(cache)))

    def data_rev(target,cfg):
        data=cfg.get("data") or {}
        if not data.get("dataset_id") and not data.get("es_index"):
            raise HTTPException(409,"需要方案内明确连接的数据源，不能使用部署默认或模拟数据")
        outcome=revisions.revision(target,data,get_settings())
        if outcome is None:
            raise HTTPException(409,"无法确认真实数据版本，未生成可应用的口径预览")
        return outcome

    @router.get("",response_model=ScopeCatalog)
    def catalog(name: str):
        target=target_for(name)
        cfg=read_profile(str(target))
        raw=(cfg.get("render") or {}).get("metric_scope_migrations") or {}
        known=definitions(cfg)
        return {
            "revision":version(target),
            "metrics":[{"id":id,"label":m.get("title") or id} for id,m in known.items()],
            "registrations":[{"name":key,"old":item["old"],"official":item["official"],
                "oldBasis":item["old_basis"],"officialBasis":item["official_basis"],
                "fields":[{"old":a,"new":b} for a,b in item.get("fields",{}).items()
                          if isinstance(a,str) and isinstance(b,str)] if isinstance(item.get("fields",{}),dict) else []}
                for key,item in (raw.items() if isinstance(raw,dict) else ()) if isinstance(item,dict)
                and all(isinstance(item.get(name),str) for name in ("old","official","old_basis","official_basis"))],
        }

    @router.post("/preview",response_model=ScopePreviewResult)
    def preview(name: str, request: ScopePreviewRequest):
        target=target_for(name)
        before=request.revision
        if before!=version(target):
            raise HTTPException(409,"正式方案已变化，请重新打开口径核对")
        cfg=read_profile(str(target))
        old,new=request.old,request.official
        params=[request.concept.strip(),request.oldBasis.strip(),request.officialBasis.strip()]
        if not all(params) or any(any(ord(ch)<32 for ch in val) for val in params):
            raise HTTPException(400,"请填口径名称及两侧适用范围与分母，不使用控制字符")
        known=definitions(cfg)
        if old==new or not all(ID.fullmatch(m) and m in known for m in (old,new)):
            raise HTTPException(400,"请选择方案里两个不同的指标")
        signature=(name,before,old,new)
        proof=request.proof
        try:
            dver=data_rev(target,cfg)
            if proof:
                with lock:
                    saved=proofs.get(proof)
                if not saved or saved[0]+_TTL<monotonic() or saved[1]!=signature or saved[2]!=dver:
                    raise HTTPException(409,"此实际数据预览已过期，请重新试跑两侧")
                samples=saved[3]
            else:
                observed=[]
                for mid in (old,new):
                    try:
                        result=modules.run_metric_preview(name,known[mid],profile_config=cfg,allow_llm=False)
                    except ValueError:
                        raise
                    except Exception as exc:
                        raise HTTPException(503,f"指标 {mid} 实际试跑未完成，请核对连接后重试") from exc
                    observed.append(observations(result))
                if before!=version(target) or data_rev(target,cfg)!=dver:
                    raise HTTPException(409,"方案或数据在试跑中已变化，请重新出预览")
                samples=tuple(observed)
                proof=token_urlsafe(24)
                with lock:
                    purge(proofs)
                    proofs[proof]=(monotonic(),signature,dver,samples)
            plan=Plan(cfg,old,new,*params,mapping_pairs(request.fields),samples)
            if len(plan.uses)>800:
                raise HTTPException(400,"此口径引用超过 800 项，请分批核对，不生成截断清单")
        except ValueError as exc:
            raise HTTPException(400,str(exc)) from exc
        token=token_urlsafe(24)
        with lock:
            purge(previews)
            # Store selections and observed shapes, not data rows or original config bytes.
            previews[token]=(monotonic(),signature,dver,tuple(params),deepcopy(plan.mapping),samples)
        return {"preview":token, "proof":proof, "oldFields":samples[0], "officialFields":samples[1],
                "uses":[use.public(plan.kept) for use in plan.uses]}

    @router.post("/apply",response_model=ScopeApplied)
    def apply(name: str, request: ScopeApplyRequest):
        target=target_for(name)
        if len(set(request.switch))!=len(request.switch) or len(set(request.keep))!=len(request.keep):
            raise HTTPException(400,"同一位置不能重复提交")
        with lock:
            saved=previews.get(request.preview)
            if not saved or saved[0]+_TTL<monotonic() or saved[1][:2]!=(name,request.revision):
                raise HTTPException(409,"此确认不是当前方案的有效预览")
            def guard():
                validate_profile_files(target)
                if not can_write(name) or version(target)!=request.revision:
                    raise HTTPException(409,"正式版本已变化或正在生成，请重新预览")
            guard()
            _,(_,_,old,new),dver,params,fields,samples=saved
            cfg=read_profile(str(target))
            if data_rev(target,cfg)!=dver:
                raise HTTPException(409,"数据已变化，未应用旧预览")
            try:
                plan=Plan(cfg,old,new,*params,fields,samples)
                parts=plan.apply(request.switch,request.keep)
                def before_write():
                    guard()
                    if data_rev(target,cfg)!=dver:
                        raise HTTPException(409,"数据已变化，未写入已过期的映射")
                replace_parts(target,parts,before_write)
            except (ValueError,OSError) as exc:
                raise HTTPException(400,"未应用口径切换："+str(exc)) from exc
            previews.pop(request.preview)
            clear_profile_caches(keep_preview_results=True)
            return {"revision":version(target),"switched":len(request.switch),"kept":len(request.keep)}

    return router
