"""Read complaint evidence using the same archive record and version as delivery."""
from contextlib import closing
import logging
from datetime import datetime, timezone
import re
from typing import Literal

from fastapi import APIRouter, HTTPException, Query, Response
from pydantic import BaseModel, Field

from terminator.report_evidence import (
    EvidencePoint, EvidenceSnapshot, current_points, detail_page, retained_points, order_scope, store_code_field,
)
from terminator.api.table_details import read_table_policy
from terminator.report_delivery_review import order_definition
from terminator.config.profile import read_profile, ProfileError
from terminator.data.dataset import DatasetVersionUnavailable
from terminator import report_archive_orders as versions
from terminator.api import order_evidence_reference

log = logging.getLogger(__name__)


class EvidenceChoice(BaseModel):
    month: str
    store: str
    label: str


class EvidenceView(BaseModel):
    basis: str
    profile: str
    current_month: str
    dataset_version: int
    choices: list[EvidenceChoice]
    point: EvidencePoint | None = None
    rate: str = ''
    status: Literal['ready','no_valid_orders','no_retained_evidence']
    details: Literal['available','not_authorized','historical_unavailable','temporarily_unavailable']


class EvidenceChatReference(BaseModel):
    basis: str = Field(pattern=r'^[a-f0-9]{64}$')
    month: str = Field(pattern=r'^[0-9]{4}-(?:0[1-9]|1[0-2])$')
    store: str = Field(default='',pattern=r'^(?:[0-9a-f]{32})?$')
    conversation: str = Field(min_length=1,max_length=120)


class EvidenceChatToken(BaseModel):
    token: str


class DetailInput(BaseModel):
    basis: str = Field(pattern=r'^[a-f0-9]{64}$')
    month: str = Field(pattern=r'^[0-9]{4}-(?:0[1-9]|1[0-2])$')
    store: str = Field(default='', pattern=r'^(?:[0-9a-f]{32})?$')
    job: str = Field(default='',pattern=r'^(?:[a-f0-9]{32})?$')
    scope: Literal['complaints','valid','cancelled','all'] = 'complaints'
    page: int = Field(default=1,ge=1,le=12500,strict=True)
    search: str = Field(default='',max_length=80)
    verify_only: bool = False


class DetailRow(BaseModel):
    order: str
    day: str
    store: str
    cancelled: bool
    complaint: bool


class DetailView(BaseModel):
    basis: str
    page: int
    total: int | None = None
    rows: list[DetailRow] = Field(default_factory=list)


def scope_grant(target,parts,dataset_id,version,month,store):
    policy=read_table_policy(target,'archive_order_evidence')
    if not policy:
        return None
    entries=policy['grants'] if set(policy)=={'grants'} else [policy]
    if not isinstance(entries,list):
        return None
    matches=[]
    for grant in entries:
        if not isinstance(grant,dict) or set(grant)!={'dataset','version','month','scope','row_filters','expires_at'}:
            continue
        expiry=grant['expires_at']
        scopes=grant['scope']
        if (grant['dataset']!=dataset_id or type(grant['version']) is not int or grant['version']!=version
                or grant['month']!=month or grant['row_filters']!=parts['data'].get('row_filters',[])
                or not isinstance(scopes,list) or any(not isinstance(x,str) or not re.fullmatch(r'(?:area|[a-f0-9]{32})',x) for x in scopes)
                or (store or 'area') not in scopes or not isinstance(expiry,str)):
            continue
        try:
            until=datetime.fromisoformat(expiry)
            if until.tzinfo is not None and until > datetime.now(timezone.utc):
                matches.append(grant)
        except ValueError:
            pass
    return matches[0] if len(matches)==1 else None


def current_grant(initial,month,store):
    target, actual, _, parts, snap, *_ = initial
    if month != actual:
        return None
    grant=scope_grant(target,parts,snap.dataset,snap.version,month,store)
    if grant:
        try:
            order_scope(parts,snap,month)
        except (ValueError,KeyError,TypeError):
            return None
    return grant


def evidence_input(initial, history, *, subject=None, checkpoint=None, store_field=None):
    target, month, basis, parts, snap, _, _, _ = initial
    cancelled, _ = order_definition(parts,month)
    same_scope = parts['data'].get('row_filters',[]) == [{'field':'order_status','op':'ne','value':cancelled}]
    return EvidenceSnapshot(basis=basis, profile=target.name, month=month,
                            points=[*current_points(parts,snap,month,subject,checkpoint,store_field=store_field),
                                    *retained_points(history if same_scope else {})])


def _table(db):
    db.execute('''CREATE TABLE IF NOT EXISTS archive_order_evidence
                  (draft TEXT NOT NULL, basis TEXT NOT NULL, evidence TEXT NOT NULL,
                   PRIMARY KEY(draft,basis))''')


def save_snapshot(db, key, snapshot):
    _table(db)
    db.execute('INSERT OR IGNORE INTO archive_order_evidence VALUES (?,?,?)',
               (key, snapshot.basis, snapshot.model_dump_json()))


def evidence_routes(connect, delivery_inputs, history, *, profile_root=None):
    router = APIRouter()

    def load(key, basis):
        with closing(connect()) as db:
            db.execute('BEGIN')
            initial = delivery_inputs(db, key)
            if initial[2] != basis:
                raise HTTPException(409,'报告引用已过期，请重新打开依据')
            _table(db)
            row=db.execute('SELECT evidence FROM archive_order_evidence WHERE draft=? AND basis=?',(key,basis)).fetchone()
            if row:
                return EvidenceSnapshot.model_validate_json(row['evidence'])
            historical = history(db,key)
        try:
            snapshot = evidence_input(initial,historical)
        except (KeyError,ValueError,TypeError,RuntimeError,OSError):
            raise HTTPException(503,'此版订单依据未能完整读取，请核对来源后重试') from None
        with closing(connect()) as db,db:
            db.execute('BEGIN IMMEDIATE')
            current = delivery_inputs(db,key)
            if current[2] != basis:
                raise HTTPException(409,'报告引用已过期，请重新打开依据')
            save_snapshot(db,key,snapshot)
        return snapshot

    def scoped_points(initial, snapshot, month, field):
        # This is a read projection only. Leave archived/persisted evidence and
        # the report generation scope untouched. Never query current rows for a past month.
        _, actual, _, parts, snap, *_ = initial
        if not field or month != actual:
            return snapshot.points
        try:
            live = current_points(parts, snap, actual, None, store_field=field)
            saved_area = next(p for p in snapshot.points if (p.month, p.store) == (actual, ''))
            if live[0] != saved_area:
                raise ValueError('current snapshot differs from the retained report total')
        except (KeyError, ValueError, TypeError, RuntimeError, OSError, StopIteration):
            raise HTTPException(503,'无法核实同版门店编码；未用店名或其他月份替代') from None
        return [live[0], *live[1:], *(p for p in snapshot.points if p.month != actual)]

    def ref_check(db,key,basis):
        initial=delivery_inputs(db,key)
        if initial[2]!=basis:
            raise HTTPException(409,'报告引用已过期，请重新打开依据')
        return initial

    def archived(db,key,job,basis):
        row=versions.load(db,key,job,basis)
        if row is None:
            raise HTTPException(404,'未找到这份报告的归档依据；不会改读当前数据')
        try:
            if row['evidence']:
                snapshot=EvidenceSnapshot.model_validate_json(row['evidence'])
                if (snapshot.basis,snapshot.profile,snapshot.month)!=(row['basis'],row['profile'],row['month']):
                    raise ValueError("unbound evidence")
            else:
                snapshot=EvidenceSnapshot(basis=row['basis'],profile=row['profile'],month=row['month'],points=[])
            source=versions.ArchiveOrderSource.model_validate_json(row['source']) if row['source'] else None
        except ValueError:
            raise HTTPException(503,'归档依据暂时无法核对，请稍后重试') from None
        return row,snapshot,source

    def archived_access(db,key,row,source,store):
        if profile_root is None or not re.fullmatch(r'history_[a-f0-9]{16}',row['profile']):
            raise HTTPException(403,'无权查看该报告的订单')
        linked=db.execute('SELECT profile FROM review_handoffs WHERE draft=?',(key,)).fetchone()
        target=profile_root/row['profile']
        if not linked or linked['profile']!=row['profile'] or target.is_symlink() or not target.is_dir():
            raise HTTPException(403,'无权查看该报告的订单')
        try:
            current=read_profile(str(target))
            data=current['data']
            expected=source.parts['data']
            if (data.get('history_origin')!=key or expected.get('dataset_id')!=data.get('dataset_id')
                 or data.get('engine')!='duckdb' or data.get('row_filters',[])!=expected.get('row_filters',[])):
                raise ValueError('source binding')
        except (OSError,ValueError,KeyError,ProfileError):
            raise HTTPException(403,'无权查看该报告的订单，请联系数据负责人') from None
        grant=scope_grant(target,source.parts,source.dataset,source.version,row['month'],store)
        if grant is None:
            raise HTTPException(403,'无权查看该版订单，请联系数据负责人')
        return target,current,grant

    def archived_snapshot(target,current,source,store):
        try:
            snap=versions.matching_snapshot(target,source)
        except (DatasetVersionUnavailable, FileNotFoundError):
            raise HTTPException(410,'此成品未留存可核对的原订单或版本已失效；保留归档汇总') from None
        except (OSError,ValueError,KeyError):
            raise HTTPException(503,'历史明细暂时无法读取，请稍后重试') from None
        if store and source.store_field and (
            store_code_field(target,source.parts,snap)!=source.store_field
            or store_code_field(target,current,snap)!=source.store_field
        ):
            raise HTTPException(403,'已无法核对本版门店编码授权，不以同名门店替代')
        return snap

    def archived_view(db,key,job,basis,month,store):
        row, aggregate, source=archived(db,key,job,basis)
        month=month or aggregate.month
        point=next((p for p in aggregate.points if (p.month,p.store)==(month,store)),None)
        details='historical_unavailable'
        if source is not None and month==aggregate.month and point is not None:
            try:
                target,current,_=archived_access(db,key,row,source,store)
                archived_snapshot(target,current,source,store)
                details='available'
            except HTTPException as exc:
                details={403:'not_authorized',410:'historical_unavailable',503:'temporarily_unavailable'}[exc.status_code]
        version=source.version if source else next((int(p.version) for p in aggregate.points
                if p.month==aggregate.month and not p.store and p.version.isdecimal()),0)
        status=('ready' if point.valid else 'no_valid_orders') if point else 'no_retained_evidence'
        return EvidenceView(basis=basis,profile=aggregate.profile,current_month=aggregate.month,dataset_version=version,
                            choices=[EvidenceChoice(month=p.month,store=p.store,label=p.label) for p in aggregate.points],
                            point=point,rate=point.rate if point else '',status=status,details=details)

    @router.get('/{key}/order-evidence')
    def read(key: str, response: Response, basis: str = Query(pattern=r'^[a-f0-9]{64}$'),
                   month: str = Query(default='',pattern=r'^(?:[0-9]{4}-(?:0[1-9]|1[0-2]))?$'),
                   store: str = Query(default='',pattern=r'^(?:[0-9a-f]{32})?$'),
                   job: str = Query(default='',pattern=r'^(?:[a-f0-9]{32})?$')) -> EvidenceView:
        response.headers['Cache-Control']='no-store'
        if job:
            with closing(connect()) as db:
                return archived_view(db,key,job,basis,month,store)
        snapshot = load(key,basis)
        select_month = month or snapshot.month
        with closing(connect()) as db:
            initial=ref_check(db,key,basis)
        field = store_code_field(initial[0],initial[3],initial[4]) if select_month == snapshot.month else None
        points = scoped_points(initial,snapshot,select_month,field)
        point = next((p for p in points if (p.month,p.store)==(select_month,store)),None)
        status = ('ready' if point.valid else 'no_valid_orders') if point else 'no_retained_evidence'
        log.info('Order evidence read scope=%s year_month=%s result=%s',
                 'store' if store else 'area',select_month,status)
        with closing(connect()) as db:
            initial=ref_check(db,key,basis)
            if select_month == snapshot.month and field != store_code_field(initial[0],initial[3],initial[4]):
                raise HTTPException(409,'门店编码依据已变化，请重新打开')
            allowed=point is not None and current_grant(initial,select_month,store) is not None
        return EvidenceView(basis=basis,profile=snapshot.profile,current_month=snapshot.month,dataset_version=initial[4].version,status=status,
                            choices=[EvidenceChoice(month=p.month,store=p.store,label=p.label) for p in points],
                            point=point,rate=point.rate if point else '',
                            details='historical_unavailable' if select_month!=snapshot.month else
                            ('available' if allowed else 'not_authorized'))

    @router.post('/{key}/order-evidence/chat-reference')
    def chat_reference(key: str, request: EvidenceChatReference, response: Response) -> EvidenceChatToken:
        response.headers['Cache-Control']='no-store'
        snapshot=load(key,request.basis)
        profile=snapshot.profile

        def verify():
            # Only the exact, already persisted summary is read; never scan details
            # or attach other report scopes, selections, notes or ledger material.
            with closing(connect()) as db:
                initial=ref_check(db,key,request.basis)
                record=db.execute('SELECT evidence FROM archive_order_evidence WHERE draft=? AND basis=?',
                                  (key,request.basis)).fetchone()
            if initial[0].name!=profile or not record:
                raise HTTPException(409,'数字依据已改变')
            same=EvidenceSnapshot.model_validate_json(record['evidence'])
            field = store_code_field(initial[0],initial[3],initial[4]) if request.store and request.month == same.month else None
            points = scoped_points(initial,same,request.month,field)
            point=next((p for p in points if (p.month,p.store)==(request.month,request.store)),None)
            if point is None:
                raise HTTPException(404,'没有这期这个范围的已确认依据')
            log.info('Order evidence referenced scope=%s year_month=%s',
                     'store' if request.store else 'area',request.month)
            return {'month':point.month,'scope':point.label,'source':point.source,
                    'complaints':point.complaints,'valid':point.valid,'rate':point.rate,
                    'rule':'按订单号去重；重复投诉只计一次，取消订单不进入分子或分母'}
        verify()
        return EvidenceChatToken(token=order_evidence_reference.issue(profile,request.conversation,verify))

    @router.post('/{key}/order-evidence/details')
    def details(key: str, request: DetailInput, response: Response) -> DetailView:
        response.headers['Cache-Control']='no-store'
        if request.job:
            def restored(db):
                row,aggregate,source=archived(db,key,request.job,request.basis)
                if source is None or request.month!=aggregate.month:
                    raise HTTPException(410,'此成品未留存可核对的原订单；保留归档汇总')
                target,current,grant=archived_access(db,key,row,source,request.store)
                point=next((p for p in aggregate.points if (p.month,p.store)==(request.month,request.store)),None)
                if point is None:
                    raise HTTPException(409,'这家店没有可核实的归档依据，不以其他范围替代')
                return target,source,archived_snapshot(target,current,source,request.store),grant
            with closing(connect()) as db:
                target,source,snap,grant=restored(db)
            if request.verify_only:
                return DetailView(basis=request.basis,page=request.page)
            try:
                total,rows=detail_page(source.parts,snap,request.month,request.store,request.scope,request.page,
                                       request.search.strip(),store_field=(source.store_field or None) if request.store else None)
            except (OSError,ValueError,RuntimeError,TypeError,KeyError):
                raise HTTPException(503,'历史明细暂时无法完整读取，请稍后重试') from None
            with closing(connect()) as db:
                if restored(db)!=(target,source,snap,grant):
                    raise HTTPException(403,'明细授权已变化，请重新打开依据')
            page=[DetailRow(order=identity,day=day,store=shop,cancelled=cancelled,complaint=complaint)
                  for identity,day,shop,cancelled,complaint in rows]
            log.info('Archived order detail read job=%s version=%d month=%s scope=%s row_count=%d',
                     request.job,snap.version,request.month,'store' if request.store else 'area',len(page))
            return DetailView(basis=request.basis,page=request.page,total=total,rows=page)

        def authorize(db, *, verify_point=True):
            initial=ref_check(db,key,request.basis)
            if initial[1]!=request.month:
                raise HTTPException(410,'历史明细不可用，请恢复对应版本的台账')
            grant=current_grant(initial,request.month,request.store)
            if not grant:
                raise HTTPException(403,'无权查看订单，请联系数据负责人')
            field = store_code_field(initial[0],initial[3],initial[4]) if request.store else None
            if request.store and verify_point:
                _table(db)
                row=db.execute('SELECT evidence FROM archive_order_evidence WHERE draft=? AND basis=?',
                               (key,request.basis)).fetchone()
                if not row or not any((p.month,p.store)==(request.month,request.store)
                                      for p in scoped_points(initial,EvidenceSnapshot.model_validate_json(row['evidence']),request.month,field)):
                    raise HTTPException(409,'这家店没有已核实且唯一归属的依据，请重新核对范围')
            return initial,grant,field

        with closing(connect()) as db:
            initial,grant,field=authorize(db)
        # No order rows are read unless this exact version and scope is authorized.
        if request.verify_only:
            return DetailView(basis=request.basis,page=request.page)
        try:
            total, rows=detail_page(initial[3],initial[4],request.month,request.store,
                                    request.scope,request.page,request.search.strip(),store_field=field)
        except (OSError,ValueError,RuntimeError,TypeError,KeyError):
            raise HTTPException(503,'订单明细暂时无法完整读取，请重试') from None
        with closing(connect()) as db:
            _, latest, latest_field=authorize(db,verify_point=False)
            if latest!=grant or latest_field!=field:
                raise HTTPException(403,'明细授权已变化，请重新打开依据')
        page=[DetailRow(order=identity,day=day,store=shop,cancelled=cancelled,complaint=complaint)
              for identity,day,shop,cancelled,complaint in rows]
        log.info('Order detail read scope=%s kind=%s page=%d row_count=%d', 'store' if request.store else 'area',
                 request.scope,request.page,len(page))
        return DetailView(basis=request.basis,page=request.page,total=total,rows=page)
    return router
