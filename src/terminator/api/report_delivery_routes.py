"""Version-bound pre-delivery review for the existing archive workflow."""
from __future__ import annotations

import hashlib
import json
import logging
import re
import shutil
from string import Formatter
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Literal
from uuid import uuid4

from fastapi import APIRouter, BackgroundTasks, HTTPException, Response
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from terminator.business_rules import RuleExecutionScope, observed_rules, rule_policy_basis
from terminator.business_rule_review import exception_checks_for_report, ungenerated_terminology_checks
from terminator.report_delivery_review import DeliveryCheck, apply_patches, carry_rate_links, measured_subject, review_items, stamp
from terminator.api.report_evidence_routes import evidence_routes, evidence_input, save_snapshot
from terminator.report_evidence import EvidenceSnapshot, add_report_notes, add_ledger_notes, report_notes, store_code_field
from terminator import report_archive_orders as versions

log=logging.getLogger(__name__)


class DeliveryReceipt(BaseModel):
    id: str
    kind: str
    label: str


class DeliveryState(BaseModel):
    basis: str
    profile: str
    month: str
    status: Literal['needs_check','listed','running','checked','error','cancelled','outdated']
    items: list[DeliveryCheck] = Field(default_factory=list)
    decisions: dict[str,str] = Field(default_factory=dict)
    files: list[DeliveryReceipt] = Field(default_factory=list)
    job: str = ''
    error: str = ''


class ArchivedDelivery(BaseModel):
    job: str
    basis: str
    profile: str
    month: str
    created: str
    dataset_version: int | None = None
    rate: str = ''
    files: list[DeliveryReceipt]


class DeliveryRequest(BaseModel):
    basis: str = Field(pattern=r'^[a-f0-9]{64}$')


class DeliveryDecision(DeliveryRequest):
    action: Literal['apply','disclose','retain','undo']
    note: str = Field(default='',max_length=800)


def _safe_filenames(parts):
    report=parts.get('report') or {}
    names=[x['filename'] for group in (report.get('outputs') or {}).values() for x in group]
    names.append(str(parts.get('render',{}).get('ledger_filename') or '分析台账.xlsx'))
    for name in names:
        if not isinstance(name,str) or not name.strip() or any(x in name for x in ('/','\\','\x00')) or name in ('.','..'):
            raise ValueError('交付文件名必须是单个文件名')
        for _,field,spec,conversion in Formatter().parse(name):
            if field is not None and (field not in ('report_date','report_date_iso','report_period') or spec or conversion):
                raise ValueError('交付文件名含不支持的日期变量')


class ArchiveBatchAuthorization:
    """Connect new scoped batches to the existing real archive review in this app."""
    def __init__(self):
        self._resolve=None

    def register(self,resolve):
        if self._resolve is not None:
            raise RuntimeError("archive batch authorization registered twice")
        self._resolve=resolve

    def __call__(self,target,cfg):
        claim=cfg["data"].get("history_origin")
        if not re.fullmatch(r"history_[a-f0-9]{16}",target.name):
            return ""
        if claim not in (None,"") and (not isinstance(claim,str) or not re.fullmatch(r"[a-f0-9]{32}",claim)):
            raise HTTPException(409,"无法核对本方案的归档交付依据")
        if self._resolve is None:
            if claim:
                raise HTTPException(409,"无法核对本方案的归档交付依据")
            return ""
        return self._resolve(target,claim,cfg)


def delivery_router(directory, connect, context, evidence_history, *, batch_gate=None, batch_origin=None, profile_root=None):
    """Use the archive router's sole database, draft revision and source facts."""
    from terminator.config.profile import read_profile
    from terminator.data import dataset
    router=APIRouter()
    outbox=directory/'delivery_files'

    def table(db):
        db.execute("""CREATE TABLE IF NOT EXISTS archive_delivery_review (
            draft TEXT PRIMARY KEY, basis TEXT NOT NULL, status TEXT NOT NULL, job TEXT NOT NULL DEFAULT '',
            items TEXT NOT NULL DEFAULT '[]', decisions TEXT NOT NULL DEFAULT '{}',
            files TEXT NOT NULL DEFAULT '[]', error TEXT NOT NULL DEFAULT '')""")

    def active(db,key):
        table(db)
        return db.execute('SELECT * FROM archive_delivery_review WHERE draft=?',(key,)).fetchone()

    def inputs(db,key):
        target, month, revision, evidence, prior, comparable, facts=context(db,key)
        if target.is_symlink() or not target.is_dir():
            raise HTTPException(409,'常规方案已不存在，不能复查')
        try:
            parts={k:v for k,v in read_profile(str(target)).items() if k!='_dir'}
            data=parts['data']
            if data.get('history_origin')!=key or data.get('engine')!='duckdb':
                raise ValueError('正式方案不再使用本期已确认真实资料')
            snapshot=dataset.current(target,data)
            if snapshot.owner!=target.name:
                raise ValueError('正式方案改为引用其他数据，不能沿用本期复查')
            current_rules=observed_rules(target)
            rule_versions=tuple(s.version for s in current_rules)
            policy=rule_policy_basis(target,current_rules)
            basis=stamp(key,revision,evidence,parts,snapshot.dataset,snapshot.version,snapshot.path.name,
                        *((rule_versions,) if rule_versions else ()),*((policy,) if policy else ()))
        except (OSError,TypeError,ValueError) as exc:
            raise HTTPException(409,f'未能固定正式报告来源：{exc}') from exc
        return target, month, basis, parts, snapshot, prior, comparable, facts

    def archive_binding(db,key):
        # Preserve the durable access boundary of the live delivery. Do not
        # require the newest dataset to be readable or equal to the old one.
        record=db.execute("""SELECT a.basis,r.digest,h.profile FROM archive_reviews a
                             JOIN reviews r ON r.id=a.draft JOIN review_handoffs h ON h.draft=a.draft
                             WHERE a.draft=?""",(key,)).fetchone()
        if record is None or profile_root is None:
            raise HTTPException(404,'未找到可访问的归档交付')
        target,month,*_=context(db,key)
        try:
            target=target.resolve(strict=True)
            if (target!=profile_root.resolve()/record['profile'] or not target.is_dir()
                    or not re.fullmatch(r"history_[a-f0-9]{16}",target.name)):
                raise ValueError("archive profile")
            parts={k:v for k,v in read_profile(str(target)).items() if k!='_dir'}
            data=parts['data']
            if (data.get('history_origin')!=key or data.get('engine')!='duckdb'
                    or not re.fullmatch(r"ds_[a-f0-9]{32}",str(data.get('dataset_id') or ""))):
                raise ValueError("archive source")
            archive=json.loads(record['basis'])
            if archive['next_month']!=month:
                raise ValueError("archive period")
            scope={name:data.get(name) for name in ('date_field','month_field','target_month','timezone')}
            scope['row_filters']=data.get('row_filters',[])
            proof=stamp('history-access-v1',key,record['digest'],archive,target.name,month,data['dataset_id'],scope)
        except (OSError,ValueError,TypeError,KeyError):
            raise HTTPException(404,'未找到可访问的归档交付') from None
        return versions.ArchiveBinding(target,month,parts,proof)

    def keep_legacy(db,key,current,active_row):
        # The older receipt did not bind the dataset/scope on its own.
        # Only migrate it while its original active permission is provable.
        if (profile_root is not None and active_row and active_row['status']=='checked'
                and active_row['basis']==current[2] and not versions.load(db,key,active_row['job'])):
            versions.save_legacy(db,key,archive_binding(db,key),active_row,current[2])

    def verified(key,data,db=None):
        if db is None:
            with closing(connect()) as db:
                return verified(key,data,db)
        current=inputs(db,key)
        if data.basis!=current[2]:
            raise HTTPException(409,'正式稿、证据或数据版本已改变，请重新检查')
        return current

    def view(value,row):
        target,month,basis,*_=value
        if not row:
            return DeliveryState(profile=target.name,month=month,basis=basis,status='needs_check')
        if row['basis']!=basis:
            return DeliveryState(profile=target.name,month=month,basis=basis,status='outdated')
        return DeliveryState(profile=target.name,month=month,basis=basis,status=row['status'],job=row['job'],
                        items=json.loads(row['items']),decisions=json.loads(row['decisions']),
                        files=json.loads(row['files']) if row['status']=='checked' else [],error=row['error'])

    if batch_gate is not None:
        def batch_proof(target,claim,cfg):
            from terminator.business_rules import period_of

            with closing(connect()) as db:
                db.execute("BEGIN")
                key=batch_origin(db,claim,target.name)
                if not key:
                    return ""  # A real non-archive handoff or an unrelated legacy name.
                value=inputs(db,key)
                actual,month,basis,parts,*_=value
                state=view(value,active(db,key))
                comparable={k:v for k,v in cfg.items() if k!='_dir'}
                if (actual.resolve()!=target or parts!=comparable or period_of(parts['data'])!=month
                    or state.status!='checked' or not state.files or not state.job):
                    raise HTTPException(409,"先复查当前归档方案及本期数据，再核对批量交付范围")
                return basis+":"+state.job
        batch_gate.register(batch_proof)

    @router.get('/{key}/delivery-check')
    def read(key:str,response:Response) -> DeliveryState:
        response.headers['Cache-Control']='no-store'
        with closing(connect()) as db:
            return view(inputs(db,key),active(db,key))

    @router.post('/{key}/delivery-check')
    def initialize(key:str,request:DeliveryRequest) -> DeliveryState:
        with closing(connect()) as db:
            initial=verified(key,request,db)
            row=active(db,key)
            if row and row['basis']==request.basis and row['status']=='running':
                return view(initial,row)
        target,month,basis,parts,snapshot,prior,comparable,facts=initial
        try:
            subject=measured_subject(parts,snapshot,month,prior,comparable,facts)
            checks=review_items(parts,subject)
            business_rules=observed_rules(target)
            checks.extend(exception_checks_for_report(parts,snapshot,month,business_rules,profile=target))
            checks.extend(ungenerated_terminology_checks(business_rules,month))
        except (OSError,TypeError,ValueError,RuntimeError) as exc:
            raise HTTPException(422,f'真实来源未完成检查：{exc}') from exc
        with closing(connect()) as db,db:
            table(db)
            db.execute('BEGIN IMMEDIATE')
            current=verified(key,request,db)
            row=active(db,key)
            if row and row['basis']==basis:
                return view(current,row)
            keep_legacy(db,key,current,row)
            kept={}
            if row:
                checks,kept=carry_rate_links(parts,subject,checks,[DeliveryCheck.model_validate(x) for x in json.loads(row['items'])],
                                             json.loads(row['decisions']))
            db.execute("""INSERT INTO archive_delivery_review(draft,basis,status,items,decisions)
                   VALUES(?,?,'listed',?,?) ON CONFLICT(draft) DO UPDATE SET
                   basis=excluded.basis,status='listed',items=excluded.items,decisions=excluded.decisions,files='[]',job='',error=''""",
                       (key,basis,json.dumps([c.model_dump() for c in checks],ensure_ascii=False),json.dumps(kept)))
            log.info('Delivery checks draft=%s version=%d required=%d suggested=%d',key,snapshot.version,
                     sum(c.kind=='required' for c in checks),sum(c.kind=='suggested' for c in checks))
            return view(current,active(db,key))

    @router.put('/{key}/delivery-check/items/{item}')
    def decide(key:str,item:str,request:DeliveryDecision) -> DeliveryState:
        with closing(connect()) as db,db:
            table(db)
            db.execute('BEGIN IMMEDIATE')
            current=verified(key,request,db)
            row=active(db,key)
            value=view(current,row)
            if value.status in ('needs_check','outdated','running'):
                raise HTTPException(409,'请先完成当前检查再处理')
            found=next((x for x in value.items if x.id==item),None)
            if not found:
                raise HTTPException(404,'本次没有该问题')
            permitted={'undo'}
            if found.patch and not found.disclosure:
                permitted.add('apply')
            if found.disclosure:
                permitted.add('disclose')
            if found.kind=='suggested':
                permitted.add('retain')
            if request.action not in permitted or (request.action=='retain' and not request.note.strip()):
                raise HTTPException(422,'无法核实的证据不能靠标记通过，人工意见须说明理由')
            if request.action=='undo':
                value.decisions.pop(item,None)
            else:
                value.decisions[item]=(request.note.strip() if request.action=='retain' else request.action)
            keep_legacy(db,key,current,row)
            db.execute("UPDATE archive_delivery_review SET decisions=?,status='listed',job='',files='[]',error='' WHERE draft=?",
                       (json.dumps(value.decisions,ensure_ascii=False),key))
            return view(current,active(db,key))

    def run(key,basis,job,state,initial):
        from terminator.agent_core import TerminatorAgent
        from terminator.api.profiles_io import write_profile
        from terminator.narrative.builder import generate_narratives
        from terminator.render.docx_report import render_all_docx
        from terminator.render.html_report import render_all_html
        from terminator.render.markdown import render_all_markdown
        from terminator.render.xlsx_ledger import render_all_ledger
        from terminator.config.profile import load_report_spec
        from terminator.progress import PreviewCancelled
        target,month,_,parts,snapshot,prior,comparable,facts=initial
        root=outbox/job
        def checkpoint(*_):
            with closing(connect()) as db:
                row=active(db,key)
                if not row or (row['basis'],row['job'],row['status'])!=(basis,job,'running'):
                    raise PreviewCancelled('复查已经取消或被替换')
        try:
            checkpoint()
            rules=RuleExecutionScope(target,month,tuple(observed_rules(target)))
            with closing(connect()) as guard:
                if inputs(guard,key)[2]!=basis:
                    raise PreviewCancelled('正式稿、证据或已确认的规则版本已经变化')
            patched=apply_patches(parts,state.items,{k for k,v in state.decisions.items() if v in ('apply','disclose')})
            _safe_filenames(patched)
            stored_field=store_code_field(target,parts,snapshot)
            version_source=versions.capture(target,parts,snapshot,stored_field) if profile_root is not None else None
            subject=measured_subject(parts,snapshot,month,prior,comparable,facts)
            checkpoint()
            with closing(connect()) as history_db:
                historical=evidence_history(history_db,key) if subject.comparable else {}
            order_evidence=evidence_input(initial,historical,subject=subject,checkpoint=checkpoint)
            version_evidence=(evidence_input(initial,historical,subject=subject,checkpoint=checkpoint,store_field=stored_field)
                              if version_source is not None and stored_field else order_evidence)
            lines=report_notes(order_evidence)
            add_report_notes(patched,lines)
            for unresolved in review_items(patched,subject):
                if unresolved.kind=='required' and not (unresolved.disclosure and state.decisions.get(unresolved.id)=='disclose'):
                    raise ValueError('修订后仍有必要检查未通过')
            templates=patched['render']['content_templates']['sections']
            live=templates['live_stats']['blocks']
            disclosures=[]
            for check in state.items:
                if check.disclosure and state.decisions.get(check.id)=='disclose':
                    disclosures.append(f'{check.title}：无法验证，未做跨期比较。')
                if check.rule=='threshold' and check.id in state.decisions:
                    disclosures.append(check.detail)
            from terminator.report_profile_handoff import literal
            for check in state.items:
                if check.kind=='suggested' and check.id in state.decisions:
                    disclosures.append('经办人复核说明：'+literal(state.decisions[check.id]))
            if disclosures:
                live.append({'type':'text','text':'\n\n'.join(disclosures)})
            with TemporaryDirectory(prefix='delivery-profile-',dir=directory) as temp:
                profile=Path(temp)
                write_profile(profile,patched)
                agent=TerminatorAgent()
                agent.snapshot=snapshot
                agent.aux_pinned=True
                agent.confirmed_rule_scope=rules
                result=agent.analyze(profile_path=temp,skip_llm=True,on_progress=checkpoint)
                measured=result.metric_results.get(subject.live_metric,{})
                if (measured.get('baseObjects'),measured.get('convertedObjects'))!=(subject.current.total,subject.current.complaints):
                    raise ValueError('渲染前真实指标与复查所核实的分子分母不一致')
                if any(isinstance(v,dict) and v.get('_error') for v in result.metric_results.values()):
                    raise ValueError('有指标未完成真实核算，未生成复查通过回执')
                narratives=generate_narratives(result,temp,None,on_progress=checkpoint,business_scope=rules)
                groups=[('html',render_all_html(result,narratives,root/'html',temp)),
                        ('markdown',render_all_markdown(result,narratives,root/'markdown',temp))]
                checkpoint()
                if load_report_spec(temp).docx_outputs:
                    groups.append(('docx',render_all_docx(result,narratives,root/'docx',temp)))
                checkpoint()
                ledger=render_all_ledger(result,root/'ledger',temp)
                from terminator.render.xlsx_ledger import _section_sheets
                if (patched['render'].get('ledgers') or _section_sheets(patched['render'])) and not ledger:
                    raise ValueError('用户选定的台账未生成')
                for workbook in ledger.values():
                    add_ledger_notes(workbook,lines)
                groups.append(('xlsx',ledger))
                if not groups[0][1] or (load_report_spec(temp).docx_outputs and not dict(groups).get('docx')):
                    raise ValueError('选中的交付格式尚未全部生成')
                files=[]
                for kind,paths in groups:
                    for index,p in enumerate(paths.values()):
                        path=Path(p)
                        if not path.is_file() or not path.stat().st_size:
                            raise ValueError('有交付文件缺失')
                        files.append(dict(id=f'{kind}-{index}',kind=kind,label=path.name,path=str(path.relative_to(root)),digest=digest(path)))
            with closing(connect()) as db,db:
                db.execute('BEGIN IMMEDIATE')
                row=active(db,key)
                if not row or (row['basis'],row['job'],row['status'])!=(basis,job,'running'):
                    raise PreviewCancelled('迟到的复查结果已作废')
                if inputs(db,key)[2]!=basis:
                    raise ValueError('本期来源已变化，请重新检查')
                files_json=json.dumps(files,ensure_ascii=False)
                save_snapshot(db,key,order_evidence)
                if version_source is not None:
                    versions.matching_snapshot(target,version_source)
                    authorized=archive_binding(db,key)
                    versions.save(db,job=job,draft=key,basis=basis,profile=target.name,month=month,files=files_json,
                                  evidence=version_evidence.model_dump_json(),source=version_source.model_dump_json(),
                                  binding=authorized.proof)
                db.execute("UPDATE archive_delivery_review SET status='checked',files=? WHERE draft=? AND job=?",
                           (files_json,key,job))
            log.info('Delivery verified draft=%s job=%s version=%d count=%d',key,job,snapshot.version,len(files))
        except Exception as exc:
            shutil.rmtree(root,ignore_errors=True)
            with closing(connect()) as db,db:
                status='cancelled' if isinstance(exc,PreviewCancelled) else 'error'
                db.execute("""UPDATE archive_delivery_review SET status=?,error=?,files='[]'
                              WHERE draft=? AND job=? AND status='running'""",
                           (status,'本次复查未完成；请核对来源或重新复查',key,job))
            log.info('Delivery not verified draft=%s job=%s result=%s',key,job,type(exc).__name__)

    def digest(path):
        with path.open('rb') as source:
            return hashlib.file_digest(source,'sha256').hexdigest()

    @router.post('/{key}/delivery-check/verify', status_code=202)
    def verify(key:str,request:DeliveryRequest,background:BackgroundTasks) -> DeliveryState:
        with closing(connect()) as db,db:
            table(db)
            db.execute('BEGIN IMMEDIATE')
            current=verified(key,request,db)
            value=view(current,active(db,key))
            if value.status=='running':
                return value
            if value.status=='checked' and value.files:
                row=active(db,key)
                previous=outbox/value.job
                if all((previous/f['path']).is_file() and digest(previous/f['path'])==f['digest'] for f in json.loads(row['files'])):
                    return value
                keep_legacy(db,key,current,row)
            if value.status in ('needs_check','outdated') or any(x.id not in value.decisions for x in value.items):
                raise HTTPException(409,'先完成本期交付检查的待办')
            job=uuid4().hex
            db.execute("UPDATE archive_delivery_review SET status='running',job=?,files='[]',error='' WHERE draft=?", (job,key))
            background.add_task(run,key,request.basis,job,value,current)
            return view(current,active(db,key))

    @router.delete('/{key}/delivery-check/jobs/{job}')
    def cancel(key:str,job:str,request:DeliveryRequest) -> DeliveryState:
        with closing(connect()) as db,db:
            table(db)
            db.execute('BEGIN IMMEDIATE')
            current=verified(key,request,db)
            row=active(db,key)
            if not row or row['job']!=job or row['status']!='running':
                raise HTTPException(409,'这次复查已经结束或变化')
            db.execute("UPDATE archive_delivery_review SET status='cancelled',files='[]' WHERE draft=? AND job=?",(key,job))
            return view(current,active(db,key))

    @router.get('/{key}/delivery-check/versions')
    def previous(key:str,response:Response) -> list[ArchivedDelivery]:
        response.headers['Cache-Control']='no-store'
        with closing(connect()) as db:
            binding=archive_binding(db,key)
            active_row=active(db,key)
            migrate=(active_row and active_row['status']=='checked'
                     and not versions.load(db,key,active_row['job']))
            rows=versions.previous(db,key,binding.proof)
        # Most list calls only read. Only a previously checked old job with
        # its original live permission still valid may be migrated.
        if migrate:
            try:
                with closing(connect()) as db:
                    current=inputs(db,key)
                    migrate=(current[2]==active_row['basis'])
            except HTTPException:
                migrate=False
            if migrate:
                with closing(connect()) as db,db:
                    db.execute('BEGIN IMMEDIATE')
                    binding=archive_binding(db,key)
                    found=active(db,key)
                    if found and found['job']==active_row['job']:
                        keep_legacy(db,key,inputs(db,key),found)
                    rows=versions.previous(db,key,binding.proof)
        values=[]
        for row in rows:
            try:
                summary=EvidenceSnapshot.model_validate_json(row['evidence']) if row['evidence'] else None
            except ValueError:
                summary=None
            area=next((p for p in summary.points if p.month==row['month'] and not p.store),None) if summary else None
            values.append(ArchivedDelivery(job=row['job'],basis=row['basis'],profile=row['profile'],month=row['month'],
                                           created=row['created'],rate=area.rate if area else '',
                                           dataset_version=int(area.version) if area and area.version.isdecimal() else None,
                                           files=[DeliveryReceipt.model_validate(x) for x in json.loads(row['files'])]))
        return values

    @router.get('/{key}/delivery-check/jobs/{job}/files/{file}',response_class=FileResponse)
    def download(key:str,job:str,file:str,inline:bool=False):
        with closing(connect()) as db:
            binding=archive_binding(db,key) if profile_root is not None else None
            row=versions.load(db,key,job,binding=binding.proof) if binding else None
            if not row:
                current=inputs(db,key)
                row=active(db,key)
                if not row or not row['job']==job or row['basis']!=current[2] or row['status']!='checked':
                    raise HTTPException(409,'未找到这份已复查成品')
            found=next((x for x in json.loads(row['files']) if x['id']==file),None)
            if not found:
                raise HTTPException(404,'本版未生成该产物')
            root=(outbox/job).resolve()
            path=(root/found['path']).resolve()
            if root not in path.parents or not path.is_file() or digest(path)!=found['digest']:
                raise HTTPException(404,'本版产物缺失或已变化，请重新复查')
            return FileResponse(path,filename=found['label'],content_disposition_type='inline' if inline and found['kind']=='html' else 'attachment',
                                headers={'Cache-Control':'no-store','X-Content-Type-Options':'nosniff',
                                         **({'Content-Security-Policy':'sandbox allow-scripts'} if inline else {})})
    router.include_router(evidence_routes(connect,inputs,evidence_history,archive_binding=archive_binding if profile_root is not None else None))
    return router
