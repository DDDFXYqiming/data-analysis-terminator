"""Ordinary report history reuses the order-evidence view, never a live ES query."""
from contextlib import asynccontextmanager, closing, suppress
import asyncio
import hashlib
import json
import logging
from pathlib import Path
import sqlite3
import time

from fastapi import APIRouter, HTTPException, Query, Response

from terminator.api.archive_selection import select_archive
from terminator.api.operations import target_for
from terminator.api.report_evidence_routes import DetailInput, DetailRow, DetailView, EvidenceChoice, EvidenceView
from terminator.config.profile import ProfileError, read_profile
from terminator.report_archive_orders import file_identity
from terminator.report_es_archive import JOB, config_matches, grants_for, open_store, sweep
from terminator.report_evidence import EvidencePoint, coded_store_id
from terminator.report_history import read_manifest


logger = logging.getLogger(__name__)


def archive_order_lifespan(data, delegate):
    @asynccontextmanager
    async def lifespan(app):
        async def cleanup():
            while True:
                await asyncio.to_thread(sweep, data)
                await asyncio.sleep(300)

        async with delegate(app):
            task = asyncio.create_task(cleanup())
            try:
                yield
            finally:
                task.cancel()
                with suppress(asyncio.CancelledError):
                    await task
    return lifespan


def es_evidence_routes(profiles: Path, outputs: Path, data: Path):
    router = APIRouter(prefix="/api/profiles/{profile}/history-order-evidence")

    def resolve(profile, archive, filename, version):
        target = target_for(profiles, profile)
        match, file = select_archive(outputs, profile, archive, "html", filename)
        if match.version != version:
            raise HTTPException(409, "成品版本已变化，请返回原文重新打开")
        record = read_manifest(outputs.resolve() / archive) or {}
        job = record.get("job_id", "")
        if (record.get("engine") != "elasticsearch" or record.get("mock") is not False
                or not isinstance(job, str) or not JOB.fullmatch(job)):
            return match, None, "historical_unavailable", None, None
        try:
            with closing(open_store(data)) as db:
                receipt = db.execute("SELECT meta FROM receipts WHERE job=?", (job,)).fetchone()
        except FileNotFoundError:
            return match, None, "historical_unavailable", None, None
        except (sqlite3.Error, OSError):
            return match, None, "temporarily_unavailable", None, None
        if not receipt:
            return match, None, "historical_unavailable", None, None
        try:
            meta = json.loads(receipt[0])
            if (meta["profile"], meta["archive"], meta["month"]) != (profile, archive, match.month):
                return match, None, "unverifiable", None, None
            signature = meta["files"].get(file.relative_to(outputs.resolve() / archive).as_posix())
            if not signature:
                return match, None, "historical_unavailable", None, None
            if signature != file_identity(file)[1]:
                return match, None, "unverifiable", None, None
            if (limit := meta["expires"]) <= time.time():
                return match, None, "expired", None, None
            cfg = read_profile(str(target))
            active = [g for g in grants_for(target) if g.identity == meta["policy"] and g.expiry > time.time()]
            if len(active) != 1 or not config_matches(active[0], cfg, cfg["data"].get("es_index")):
                return match, None, "not_authorized", None, None
            if match.month != active[0].month:
                return match, None, "unverifiable", None, None
            if select_archive(outputs, profile, archive, "html", filename)[0].version != version:
                raise HTTPException(409, "成品版本已变化，请返回原文重新打开")
            return match, job, "available", meta, active[0]
        except (sqlite3.Error, OSError, ValueError, TypeError, KeyError, ProfileError):
            return match, None, "temporarily_unavailable", None, None

    def rows_for(job, meta):
        try:
            with closing(open_store(data)) as db:
                row = db.execute("SELECT rows FROM receipts WHERE job=? AND expires>?", (job,time.time())).fetchone()
            if not row or row[0] is None:
                raise HTTPException(410, "历史明细留存已到期，不用当前数据替代")
            if hashlib.sha256(row[0].encode()).hexdigest() != meta["rows_sha256"]:
                raise HTTPException(409, "无法核对明细是否是这份成品所用版本，不读取")
            rows = [DetailRow(order=a,day=b,store=c,cancelled=d,complaint=e) for a,b,c,d,e in json.loads(row[0])]
            if (sum(not row.cancelled for row in rows), sum(row.complaint for row in rows)) != (meta["base"], meta["complaints"]):
                raise ValueError("aggregate")
            return rows
        except (sqlite3.Error,OSError,ValueError,TypeError,KeyError):
            raise HTTPException(503,"历史明细暂时无法读取，请重试；原成品不变") from None

    def store_key(grant, row):
        return coded_store_id(grant.store_field, row.store) if grant.store_field else ""

    def point_for(month, label, store, version, rows):
        cancelled = sum(row.cancelled for row in rows)
        return EvidencePoint(month=month,label=label,store=store,source="archive",version=version,
                             total=len(rows),cancelled=cancelled,valid=len(rows)-cancelled,
                             complaints=sum(row.complaint for row in rows))

    @router.get("")
    def summary(profile: str, archive: str, filename: str, response: Response,
                version: str = Query(pattern=r"^[a-f0-9]{64}$"),
                month: str = Query(default="",pattern=r"^(?:[0-9]{4}-(?:0[1-9]|1[0-2]))?$"),
                store: str = Query(default="",pattern=r"^(?:[a-f0-9]{32})?$")) -> EvidenceView:
        response.headers["Cache-Control"]="no-store"
        match, job, state, meta, grant = resolve(profile,archive,filename,version)
        period = match.month or ""
        blank = dict(basis=version,profile=profile,current_month=period,dataset_version=0,choices=[],
                     status="no_retained_evidence")
        if not job:
            return EvidenceView(**blank,details=state)
        whole = EvidencePoint(month=period,label="全区",source="archive",version=version,total=None,cancelled=None,
                              valid=meta["base"],complaints=meta["complaints"])
        rows = []
        try:
            rows = rows_for(job, meta)
        except HTTPException as exc:
            state = {409:"unverifiable",410:"expired",503:"temporarily_unavailable"}[exc.status_code]
        per_store = {}
        if grant.store_field:
            for row in rows:
                key = store_key(grant,row)
                per_store.setdefault(key,[]).append(row)
        choices = [EvidenceChoice(month=period,store="",label="全区"), *(
            EvidenceChoice(month=period,store=key,label="门店码 " + members[0].store)
            for key,members in sorted(per_store.items(),key=lambda item:item[1][0].store))]
        month = month or period
        if month != period or store and store not in per_store:
            chosen = None
        elif store:
            group = per_store[store]
            chosen = point_for(period,"门店码 "+group[0].store,store,version,group)
        else:
            chosen = point_for(period,"全区","",version,rows) if state=="available" else whole
        _, latest, latest_state, latest_meta, _ = resolve(profile,archive,filename,version)
        if not latest or latest_meta != meta:
            return EvidenceView(**blank,details=latest_state if not latest else "unverifiable")
        return EvidenceView(basis=version,profile=profile,current_month=period,dataset_version=0,choices=choices,
                            point=chosen,rate=chosen.rate if chosen else "",
                            status=("ready" if chosen.valid else "no_valid_orders") if chosen else "no_retained_evidence",
                            details=state if chosen else "historical_unavailable")

    @router.post("/details")
    def details(profile: str, archive: str, filename: str, request: DetailInput, response: Response) -> DetailView:
        response.headers["Cache-Control"]="no-store"
        def access():
            match, job, state, meta, grant = resolve(profile,archive,filename,request.basis)
            if not job:
                status, message = {
                    "not_authorized": (403, "该版订单未获授权或授权已撤销"),
                    "expired": (410, "历史明细已过期"),
                    "historical_unavailable": (410,"未留存该版明细"),
                    "unverifiable": (409, "无法证明明细属于当前历史成品"),
                    "temporarily_unavailable": (503, "历史明细暂时无法读取，请稍后重试"),
                }[state]
                raise HTTPException(status,message)
            if request.job or request.month != match.month:
                raise HTTPException(410,"此归档未留存其他月份的明细")
            return job, meta, grant
        job, meta, grant = access()
        rows = rows_for(job,meta) if not request.verify_only or request.store else []
        if request.store:
            rows = [row for row in rows if store_key(grant,row)==request.store]
            if not rows:
                raise HTTPException(409,"该版没有可核实的这个门店，不改查全区或同名门店")
        if request.verify_only:
            return DetailView(basis=request.basis,page=request.page)
        needle=request.search.casefold().strip()
        eligible = [row for row in rows if (not needle or needle in row.order.casefold() or needle in row.store.casefold())
                    and (request.scope=="all" or request.scope=="complaints" and row.complaint
                         or request.scope=="cancelled" and row.cancelled or request.scope=="valid" and not row.cancelled)]
        if access()[:2] != (job,meta):
            raise HTTPException(403,"明细授权已变化，请重新打开")
        offset=(request.page-1)*20
        page = eligible[offset:offset+20]
        logger.info("Archived ES order evidence read job=%s period=%s scope=%s kind=%s returned=%d",
                    job, request.month, "store" if request.store else "area", request.scope, len(page))
        return DetailView(basis=request.basis,page=request.page,total=len(eligible),rows=page)

    return router
