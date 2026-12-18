"""Isolated candidates visible only after explicit, verified activation."""
from __future__ import annotations

import logging
import re
import secrets
import shutil
import time
from contextlib import ExitStack
from copy import deepcopy
from decimal import Decimal
from dataclasses import dataclass, field
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event, Lock

from elasticsearch.helpers import streaming_bulk

from terminator.api import profiles_io
from terminator.api.migration_rows import mapping_for, prove, read_rows, serial
from terminator.config.profile import read_profile
from terminator.config.settings import get_settings
from terminator.data import dataset
from terminator.data.es_client import create_es_client
from terminator.data.revisions import digest, revision
from terminator.data.source import engine_of

log = logging.getLogger("terminator.api")
_MIN_PREFIX = re.compile(r"[a-z0-9][a-z0-9_-]{2,50}-\Z", re.ASCII)
_NAME = re.compile(r"[a-z_][a-z0-9_-]{1,48}\Z", re.ASCII)
_TTL = 20 * 60
_MAX_PENDING = 6


def valid_prefix(value):
    return isinstance(value, str) and bool(_MIN_PREFIX.fullmatch(value)) and not value.startswith(("profile.", "prod-", "production-"))


@dataclass
class Candidate:
    token: str
    source: Path
    source_version: str
    source_data_version: object
    target_engine: str
    mode: str
    existing: Path | None = None
    existing_version: str | None = None
    existing_data_version: object = None
    created: float = field(default_factory=time.monotonic)
    cancel: Event = field(default_factory=Event)
    state: str = "planned"
    hidden: Path | None = None
    destination: Path | None = None
    new_dataset: Path | None = None
    es_index: str | None = None
    created_index: bool = False
    target_data_version: object = None
    summary: dict = field(default_factory=dict)
    failure: str | None = None
    # Never persist credentials, raw records, or provider errors in a public receipt.

    def active(self):
        if self.cancel.is_set() or time.monotonic() - self.created > _TTL:
            raise ValueError("迁移已取消或超时，原方案未更改")


def _remove_candidate(item: Candidate):
    if item.new_dataset and item.new_dataset.is_dir() and item.new_dataset.resolve() == item.new_dataset:
        shutil.rmtree(item.new_dataset)
        item.new_dataset = None
    if item.hidden and item.hidden.is_dir() and item.hidden.resolve() == item.hidden:
        shutil.rmtree(item.hidden)
        item.hidden = None
    if item.created_index and item.es_index:
        settings=get_settings()
        # Do not delete a target based on name, and never delete if the
        # deployment changed the namespace during staging.
        prefix=settings.es_profile_migration_prefix
        if not valid_prefix(prefix) or item.es_index != prefix + item.token:
            raise ValueError("迁移配置已变，保留未启用的隔离索引供管理员核对")
        with create_es_client(settings) as es:
            if not es.indices.exists(index=item.es_index):
                item.created_index=False
                return
            md=es.indices.get_mapping(index=item.es_index)
            if set(md)!={item.es_index} or md[item.es_index]["mappings"].get("_meta",{}).get("dat_migration")!=item.token:
                raise ValueError("无法核实待清理索引的归属，未删除任何索引")
            es.indices.delete(index=item.es_index)
            item.created_index=False


def _client(stack, owner, data):
    if engine_of(data)=="duckdb":
        return {}
    settings=get_settings()
    es=stack.enter_context(create_es_client(settings))
    return {"es":es.options(request_timeout=8,max_retries=0),"index":data.get("es_index") or settings.es_index}


def _numeric_proof(results):
    # Only portable plans that the preflight accepted are computed. Presentation
    # scope, engine indicator, and execution time are not business numbers.
    noise={"engine", "version", "datasetId", "elapsedMs"}
    return {key:{k:v for k,v in val.items() if k not in noise} for key,val in results.items() if isinstance(val,dict)}


def _analyze(home: Path, snapshot=None):
    from terminator.agent_core import TerminatorAgent

    agent = TerminatorAgent()
    agent.snapshot = snapshot
    return agent.analyze(profile_path=str(home), skip_llm=True)


def _render_proof(report, profile: Path, workspace: Path):
    from terminator.config.profile import load_report_spec
    from terminator.render.markdown import (
        _build_filename_vars, _report_data_to_dict, _resolve_filename, render_all_markdown,
    )

    from openpyxl import load_workbook
    from terminator.render.xlsx_ledger import render_all_ledger

    def check_filename(name):
        if not name or Path(name).name != name or name in {".", ".."} or any(c in name for c in ("/", "\\", ":")):
            raise ValueError("成品文件名不能安全核对，未启用")

    # Exact existing deterministic renderers, without external models.
    # Reject paths leaving the proof directory before invoking the renderers.
    spec = load_report_spec(str(profile))
    values = _build_filename_vars(_report_data_to_dict(report))
    for output in spec.markdown_outputs:
        check_filename(_resolve_filename(output.filename, values))
    config = read_profile(str(profile)).get("render") or {}
    check_filename(str(config.get("ledger_filename") or "分析台账.xlsx"))
    with TemporaryDirectory(dir=workspace, prefix="render-proof-") as temporary:
        folder = Path(temporary)
        md = render_all_markdown(report, {}, folder / "markdown", str(profile))
        checks = {"markdown:" + key: digest(p.read_text(encoding="utf-8")) for key, p in md.items()}
        for key, path in render_all_ledger(report, folder / "xlsx", str(profile)).items():
            book = load_workbook(path, read_only=True, data_only=False)
            try:
                content = tuple((sheet.title, tuple(tuple((c.data_type, c.value, c.number_format) for c in row)
                                                    for row in sheet.iter_rows())) for sheet in book.worksheets)
                checks["xlsx:" + key] = digest(content)
            finally:
                book.close()
        return checks


class MigrationCandidates:
    def __init__(self, root, operation_version):
        self.root=root.resolve()
        self.staging=self.root.parent/"data"/"migration-candidates"
        self.version=operation_version
        self._lock=Lock()
        self.items: dict[str,Candidate]={}

    def _read(self, name, token):
        item=self.items.get(token)
        if not item or item.source.name!=name:
            raise ValueError("未找到当前方案的迁移检查，请重新预检")
        return item

    def plan(self, source, source_cfg, engine, mode, existing=None, existing_cfg=None):
        settings=get_settings()
        sv=revision(source,source_cfg["data"],settings)
        dv=revision(existing,existing_cfg["data"],settings) if existing else None
        if sv is None or (existing and dv is None):
            raise ValueError("无法核对当前数据身份，请重新预检")
        item=Candidate(secrets.token_hex(16),source,self.version(source),sv,engine,mode,existing,
                       self.version(existing) if existing else None,dv)
        expired=[]
        with self._lock:
            for key,p in list(self.items.items()):
                if time.monotonic()-p.created>_TTL and p.state!="running":
                    expired.append(self.items.pop(key))
            if len(self.items)>=_MAX_PENDING:
                raise ValueError("已有多个未完成候选，请先放弃不用的候选再试")
            self.items[item.token]=item
        for old in expired:
            if old.state not in ("enabled","cancelled"):
                try:_remove_candidate(old)
                except Exception:log.warning("migration candidate cleanup pending %s",old.token)
        return item.token

    def current(self, name, token):
        with self._lock:
            t=self._read(name,token)
            return {"status":t.state,"candidate":t.destination.name if t.destination else None,
                    "summary":t.summary,"error":t.failure}

    def _source_unchanged(self,item):
        current=read_profile(str(item.source))
        if (self.version(item.source)!=item.source_version
                or revision(item.source,current["data"],get_settings())!=item.source_data_version):
            raise ValueError("来源方案配置或数据版本已经变化，请重新预检")
        return current

    def _other_unchanged(self,item):
        other=read_profile(str(item.existing))
        if (self.version(item.existing)!=item.existing_version
                or revision(item.existing,other["data"],get_settings())!=item.existing_data_version):
            raise ValueError("目标已有数据或保存范围变了，请重新预检")
        return other

    def prepare(self, name, token, target_name):
        if not _NAME.fullmatch(target_name):
            raise ValueError("请用 2–49 个小写字母、数字、下划线或连字符作为候选标识")
        with self._lock:
            item=self._read(name,token)
            item.active()
            if item.state!="planned":
                raise ValueError("已经处理这个候选，请读取当前状态")
            target=self.root/target_name
            if target.exists() or target.is_symlink():
                raise ValueError("候选名称已使用，不会覆盖任何方案")
            item.destination=target
            item.state="running"
        try:
            self._prepare(item)
            with self._lock:
                item.active()
                item.state="ready"
        except Exception as exc:
            item.failure=str(exc) if isinstance(exc,ValueError) else "迁移执行失败，原方案保留"
            try:_remove_candidate(item)
            except Exception:
                log.warning("isolated migration pending cleanup %s",item.token)
                item.failure += "；未启用候选，个别隔离资源需要管理员核对后再清理"
            with self._lock:
                item.state="cancelled" if item.cancel.is_set() else "failed"
        return self.current(name,token)

    def _prepare(self,item):
        cfg=self._source_unchanged(item)
        data=cfg["data"]
        schema={k:data["field_types"][k] for k in data["required_fields"]}
        identity=list(data["identity_fields"])
        settings=get_settings()
        with ExitStack() as stack:
            origin=prove(read_rows(owner=item.source,data=data,schema=schema,guard=item.active,
                                   **_client(stack,item.source,data)),identity)
            rows, row_digest=origin
            if not rows:
                raise ValueError("当前范围没有能对账的数据；没有创建空候选")
            # Captures data profile AFTER source proof, before any target mutation.
            self._source_unchanged(item)
            other=self._other_unchanged(item) if item.existing else None
            candidate_data=deepcopy(data)
            for key in ("engine","dataset_id","es_index","connected_read_only","_corrections"):
                candidate_data.pop(key,None)
            candidate_data.update(engine=item.target_engine,adapter="field_pool",portable=True)
            if item.target_engine=="duckdb":
                candidate_data["dataset_id"] = other["data"]["dataset_id"] if other else dataset.new_id()
                if other is None:
                    candidate_directory=dataset.directory(item.destination,candidate_data)
                    item.active()
                    candidate_directory.mkdir(parents=True,exist_ok=False)
                    item.new_dataset=candidate_directory
                    dataset.publish_rows(item.destination,candidate_data,schema,lambda:(len(rows),iter(rows)),
                                         replace=True,expected=0,identity=identity)
            elif other is not None:
                target_index=other["data"].get("es_index")
                if not target_index or target_index!=settings.es_profile_bind_index:
                    raise ValueError("重新绑定 ES 需要部署显式授权的只读索引")
                candidate_data.update(es_index=target_index,connected_read_only=True)
            else:
                prefix=settings.es_profile_migration_prefix
                if not valid_prefix(prefix):
                    raise ValueError("部署没有有效的迁移专用命名空间")
                target_index=prefix+item.token
                candidate_data["es_index"]=target_index
                es=stack.enter_context(create_es_client(settings)).options(request_timeout=8,max_retries=0)
                item.active()
                # Create-only; do not continue on already-exists, even if empty.
                es.indices.create(index=target_index, mappings=mapping_for(schema,item.token),
                                  settings={"number_of_replicas":0})
                item.es_index=target_index
                item.created_index=True
                def actions():
                    for i,row in enumerate(rows):
                        item.active()
                        yield {"_index":target_index,"_op_type":"create","_id":str(i),
                               "_source":{k:serial(v) if hasattr(v,"isoformat") or isinstance(v,Decimal) else v
                                          for k,v in row.items()}}
                for ok,_ in streaming_bulk(es,actions(),chunk_size=500,max_chunk_bytes=4_000_000,
                                           raise_on_exception=True,raise_on_error=False,max_retries=0):
                    if not ok:raise ValueError("候选索引写入未完成，未启用；原索引不受影响")
                es.indices.refresh(index=target_index)
            owner=item.existing or item.destination
            other_rows,other_proof=prove(read_rows(owner=owner,data=candidate_data,schema=schema,guard=item.active,
                                                   **_client(stack,owner,candidate_data)),identity)
            if len(other_rows)!=len(rows) or other_proof!=row_digest:
                raise ValueError("两端有效行、字段值或精度不一致，拒绝启用候选")
            target_version=revision(owner,candidate_data,settings)
            if target_version is None:
                raise ValueError("无法核对候选数据的确切版本")
            item.active()
            if self.staging.resolve()!=self.staging:
                raise ValueError("候选目录不是可信直达目录")
            home=self.staging/item.token
            home.mkdir(parents=True,exist_ok=False)
            item.hidden=home
            parts={k:deepcopy(cfg[k]) for k in profiles_io.PARTS if k in cfg}
            parts["data"]=candidate_data
            profiles_io.write_profile(home,parts)
            source_report = _analyze(item.source)
            snapshot = dataset.current(owner, candidate_data) if item.target_engine=="duckdb" else None
            candidate_report = _analyze(home, snapshot)
            baseline = _numeric_proof(source_report.metric_results)
            probe = _numeric_proof(candidate_report.metric_results)
            publication = _render_proof(source_report, item.source, home)
            if publication != _render_proof(candidate_report, home, home):
                raise ValueError("两侧报告正文或台账不同，未启用候选")
            self._source_unchanged(item)
            if (revision(owner,candidate_data,settings)!=target_version or digest(baseline)!=digest(probe)
                    or not baseline):
                raise ValueError("候选的实际指标或数据版本未通过对账，未启用")
            item.target_data_version=target_version
            item.summary={"rows":len(rows),"metrics":len(baseline),"target":candidate_data.get("es_index") or f"本地数据 v{snapshot.version}",
                          "scope":"当前已保存范围，不复制归档","rowProof":row_digest[:12],"verifiedOutputs":len(publication)}

    def activate(self,name,token):
        with self._lock:
            item=self._read(name,token)
            item.active()
            if item.state!="ready":raise ValueError("候选尚未通过核对或已经处理")
            self._source_unchanged(item)
            if item.existing:
                self._other_unchanged(item)
            owner=item.existing or item.destination
            staged=read_profile(str(item.hidden))
            if revision(owner,staged["data"],get_settings())!=item.target_data_version:
                raise ValueError("候选版本变了，未启用；先重新预检")
            item.destination.mkdir(parents=False,exist_ok=False)
            try:item.hidden.replace(item.destination)
            except BaseException:
                item.destination.rmdir()
                raise
            item.state="enabled"
        from terminator.config.profile import clear_profile_caches
        clear_profile_caches(keep_preview_results=True)
        return self.current(name,token)

    def discard(self,name,token):
        with self._lock:
            item=self._read(name,token)
            if item.state=="enabled":
                raise ValueError("已启用的新方案不会通过放弃候选操作删除，原方案仍保留")
            item.cancel.set()
            if item.state!="running":
                _remove_candidate(item)
                item.state="cancelled"
        return self.current(name,token)
