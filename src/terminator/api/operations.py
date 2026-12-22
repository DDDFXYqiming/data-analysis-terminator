from __future__ import annotations

import hashlib
import hmac
import json
import logging
import re
import secrets
import sqlite3
import time
from contextlib import ExitStack, closing
from pathlib import Path
from typing import TYPE_CHECKING, Annotated, Any, Literal

from fastapi import APIRouter, File, Form, HTTPException, Request, Response, UploadFile
from pydantic import BaseModel, ConfigDict, Field, TypeAdapter, ValidationError

from terminator import chat_saved_layout
from terminator.analysis.shared_thresholds import DeclaredRule
from terminator.api.import_archive import ArchiveStore
from terminator.api.formal_profile_changes import field_change, title_change
from terminator.config.profile import read_profile
from terminator.data import dataset
from terminator.data.es_import_merge import declared_fields
from terminator.data.source import local
from terminator.config.settings import get_settings

if TYPE_CHECKING:
    from terminator.api.resumable_import import ImportUploads

log = logging.getLogger("terminator.api")
TTL = 300
OWNER = secrets.token_hex(12)
TERMINAL = ("done", "failed", "rejected", "expired", "changed", "unknown")


class RequestBase(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, allow_inf_nan=False)
    requestId: str = Field(pattern=r"^[a-f0-9]{32}$")
    profile: str = Field(min_length=1, max_length=128)
    revision: str = Field(pattern=r"^[a-f0-9]{64}$")


class Generate(RequestBase):
    kind: Literal["generate"]


class ImportRows(RequestBase):
    kind: Literal["import"]
    filename: str = Field(min_length=1, max_length=512)
    sha256: str = Field(pattern=r"^[a-f0-9]{64}$")
    recreate: bool
    mapping: dict[str, str]
    appendByContent: bool = False
    mergeFields: list[str] | None = None
    archiveToken: str | None = Field(default=None, pattern=r"^[a-f0-9]{48}$")
    uploadToken: str | None = Field(default=None, pattern=r"^[a-f0-9]{48}$")

    @property
    def archive_binding(self) -> tuple[str, ...]:
        return self.profile, self.revision, self.filename, self.sha256


class SavedLayoutRef(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    turnId: str = Field(pattern=r"^[a-f0-9]{32}$")
    stepId: str = Field(pattern=r"^[A-Za-z0-9_.:-]{1,120}$")


class SavedLayoutAnchor(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    conversationId: str = Field(pattern=r"^[A-Za-z0-9._-]{1,120}$")
    changes: list[SavedLayoutRef] = Field(min_length=1, max_length=chat_saved_layout.LIMIT)


class SaveBody(RequestBase):
    kind: Literal["body"]
    parts: dict[Literal["report", "render"], dict[str, Any]] = Field(min_length=1)
    savedLayout: SavedLayoutAnchor | None = None


class LedgerHeaderProof(BaseModel):
    model_config = ConfigDict(extra="forbid")
    token: str = Field(pattern=r"^[a-f0-9]{32}$")
    keys: list[str] = Field(min_length=1, max_length=100)


class SaveLedgers(RequestBase):
    kind: Literal["ledgers"]
    ledgers: dict[str, dict[str, Any]]
    headerReviews: list[LedgerHeaderProof] | None = Field(default=None, max_length=100)


class MoveLedgerTable(RequestBase):
    kind: Literal["move-ledger-table"]
    section: str = Field(min_length=1, max_length=140)
    index: int = Field(ge=0)


class RenameProfile(RequestBase):
    kind: Literal["rename-profile"]
    title: str = Field(min_length=1, max_length=50)


class EditProfileField(RequestBase):
    kind: Literal["edit-field"]
    field: str = Field(min_length=1, max_length=128)
    change: Literal["rename", "type", "alias"]
    value: str = Field(max_length=128)


class SaveSharedBindings(RequestBase):
    kind: Literal["shared-bindings"]
    declaration: DeclaredRule
    replace: bool


Spec = Annotated[Generate | ImportRows | SaveBody | SaveLedgers | MoveLedgerTable | RenameProfile | EditProfileField | SaveSharedBindings,
                 Field(discriminator="kind")]
adapter = TypeAdapter(Spec)


def _spec_digest(spec: Spec) -> str:
    body = spec.model_dump()
    if isinstance(spec, SaveBody) and spec.savedLayout is None:
        body.pop("savedLayout")
    if isinstance(spec, SaveLedgers) and spec.headerReviews is None:
        body.pop("headerReviews")
    if isinstance(spec, ImportRows) and not spec.appendByContent:
        body.pop("appendByContent")
    if isinstance(spec, ImportRows) and spec.mergeFields is None:
        body.pop("mergeFields")
    if isinstance(spec, ImportRows) and spec.uploadToken is None:
        body.pop("uploadToken")
    return digest(body)


class Rejection(BaseModel):
    proof: str


class Receipt(BaseModel):
    id: str
    requestId: str
    profile: str
    kind: Literal["generate", "import", "body", "ledgers", "move-ledger-table", "rename-profile", "edit-field", "shared-bindings"]
    status: Literal["review", "running", "done", "failed", "rejected", "expired", "changed", "unknown"]
    expiresAt: float
    revision: str
    result: dict[str, Any] | None = None


class Review(Receipt):
    proof: str
    impact: list[str]


def digest(data: Any) -> str:
    try:
        raw = json.dumps(data, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)
    except (TypeError, ValueError) as exc:
        raise HTTPException(400, "无法核对操作参数，请检查数据格式") from exc
    return hashlib.sha256(raw.encode()).hexdigest()


def file_digest(upload: UploadFile) -> str:
    sha = hashlib.sha256()
    upload.file.seek(0)
    for part in iter(lambda: upload.file.read(1024 * 1024), b""):
        sha.update(part)
    upload.file.seek(0)
    return sha.hexdigest()


def target_for(root: Path, name: str) -> Path:
    if name in {".", ".."} or re.search(r'[/\:\x00-\x1f]', name) or name.strip() != name:
        raise HTTPException(400, "方案标识无效")
    target = root / name
    if not target.is_dir() or target.resolve() != root.resolve() / name:
        raise HTTPException(404, "未找到可用方案")
    return target


def import_identity(data: dict, recreate: bool, append_by_content: bool) -> list[str]:
    if data.get("connected_read_only") is True:
        raise ValueError("此方案连接既有索引，仅供读取，不可导入或替换。可单独创建本地方案。")
    if local(data) or recreate:
        if append_by_content:
            raise ValueError("按整行追加只用于未设置记录标识的 Elasticsearch 方案")
        return []
    identity = declared_fields(data)
    if identity and append_by_content:
        raise ValueError("此方案已设置记录标识，请使用合并更新")
    if not identity and not append_by_content:
        raise ValueError("此方案未配置记录标识（identity_fields）。请先设置记录标识，或明确选择按整行追加；必填字段不会自动成为标识")
    return identity


def impact_of(spec: Spec, target: Path, *, private: dict | None = None) -> list[str]:
    cfg = read_profile(str(target))
    data = cfg.get("data") or {}
    report = cfg.get("report") or {}
    render = cfg.get("render") or {}
    lines = [f"方案　{report.get('title') or spec.profile}（{spec.profile}）"]
    if isinstance(spec, SaveSharedBindings):
        from terminator.api.shared_binding_edit import review_bindings

        try:
            lines.extend(review_bindings(target, cfg, spec.declaration, spec.replace, private))
        except (OSError, RuntimeError, ValueError) as exc:
            raise HTTPException(422, str(exc)) from exc
    if isinstance(spec, RenameProfile):
        before, title, _ = title_change(target, spec.title)
        if before == title:
            raise HTTPException(400, "显示名没有变化")
        lines.extend([f"显示名　{before} → {title}", "方案 ID、数据、章节和已有成品不变。"])
    if isinstance(spec, EditProfileField):
        _, changes = field_change(target, spec.field, spec.change, spec.value)
        lines.extend(changes)
    if isinstance(spec, (Generate, ImportRows)):
        if local(data):
            active = dataset.versions(target, data)
            last = f"v{active[0].version} · {active[0].rows} 行" if active else "首次导入"
            lines.append(f"本地数据集　{data['dataset_id']}（{last}）")
        else:
            lines.append(f"索引　{data.get('es_index') or get_settings().es_index}")
    if isinstance(spec, Generate):
        lines.append("统计月份　" + str(data.get("target_month") or "不限定"))
        lines.append("按已保存配置生成一份新报告，可能调用模型并产生费用。")
    if isinstance(spec, ImportRows):
        lines += [f"文件　{spec.filename}", f"文件摘要　{spec.sha256[:12]}",
                  f"列映射　采用 {sum(bool(v) for v in spec.mapping.values())} 列，忽略 {sum(not v for v in spec.mapping.values())} 列",
                  "将重建索引并替换原有记录，请先确认已有备份。" if spec.recreate else "保留其他记录，按当前方案的记录标识写入或更新。"]
        if local(data):
            lines[-1] = ("替换全部明细，原版本保留。" if spec.recreate
                         else "按明细行追加，保留原版本。重复批次或重复行标识会被拒绝。")
            if spec.mergeFields:
                lines[-1:] = ["按行标识合并　" + " + ".join(data["identity_fields"]),
                              "仅更新　" + "、".join(spec.mergeFields),
                              "选中列的空值会清空原值。新记录导入全部映射列，保留上个版本。"]
        elif not spec.recreate:
            keys = import_identity(data, False, spec.appendByContent)
            lines[-1:] = ([
                "记录标识　" + " + ".join(keys),
                "按上述标识查找现有工单：唯一匹配时更新所选列，未匹配新增。发现重复无法唯一对应时拒绝，不自动清理。",
            ] if keys else ["未设置记录标识。本次明确选择按整行追加；改过内容的同一工单可能另增一条，不按工单号覆盖。本次不能逐行预估新增，执行后以实际回执为准。"])
            if spec.mergeFields is not None:
                lines[-1] = ("只新增　已有记录不变。" if not spec.mergeFields else
                             "仅更新　" + "、".join(spec.mergeFields) + "。空值会清空原值。")
    if isinstance(spec, MoveLedgerTable):
        from terminator.api.ledger_transfer import plan_ledger_transfer

        try:
            _, change = plan_ledger_transfer(cfg, spec.section, spec.index)
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
        lines.extend([f"工作表　{change['sheet']}", f"原小节　{change['sectionTitle']}",
                      "此表继续只出现在 Excel；以后在台账维护，不再依赖原小节。",
                      "保留指标、取数、字段顺序、排序、导出范围和续表设置；不修改历史成品。"])
    if isinstance(spec, SaveLedgers):
        old = set(render.get("ledgers") or {})
        lines.append(f"台账　由 {len(old)} 份更新为 {len(spec.ledgers)} 份")
        if old - spec.ledgers.keys():
            lines.append("将移除　" + "、".join(sorted(old - spec.ledgers.keys())))
    if isinstance(spec, SaveBody):
        new = spec.parts.get("report", report)
        def nodes(r):
            return {str(item["id"]): item.get("title") or str(item["id"])
                    for chapter in r.get("chapters", [])
                    for item in [chapter, *chapter.get("sections", [])]}
        try:
            before, after = nodes(report), nodes(new)
        except (TypeError, KeyError, AttributeError) as exc:
            raise HTTPException(400, "章节配置格式错误，请修正后再提交") from exc
        lines.append("将覆盖　" + "、".join("正文结构" if k == "report" else "排版配置" for k in spec.parts))
        if before.keys() - after.keys():
            lines.append("将移除　" + "、".join(str(before[k]) for k in before if k not in after))
        if after.keys() - before.keys():
            lines.append("将新增　" + "、".join(str(after[k]) for k in after if k not in before))
        for k in before.keys() & after.keys():
            if before[k] != after[k]:
                lines.append(f"改名　{before[k]} → {after[k]}")
    return lines

class Operations:
    def __init__(self, path: Path, *, uploads: ImportUploads | None = None):
        self.uploads = uploads
        self.path = path
        self.archives = ArchiveStore()

    def connect(self):
        self.path.parent.mkdir(exist_ok=True, parents=True)
        db = sqlite3.connect(self.path, timeout=8)
        db.row_factory = sqlite3.Row
        db.execute("""
            CREATE TABLE IF NOT EXISTS actions (
              id TEXT PRIMARY KEY, request_id TEXT UNIQUE NOT NULL, kind TEXT NOT NULL,
              profile TEXT NOT NULL, revision TEXT NOT NULL, params TEXT NOT NULL,
              proof TEXT NOT NULL, status TEXT NOT NULL, expires REAL NOT NULL,
              owner TEXT NOT NULL, result TEXT
            )
        """)
        return db

    def create(self, spec: Spec, impact: list[str], merge_plan: str | None = None, *, private: dict | None = None) -> dict:
        op = secrets.token_hex(16)
        proof = secrets.token_urlsafe(32)
        expires = time.time() + TTL
        details = {"_mergePlan": merge_plan} if merge_plan is not None else (private or {})
        try:
            with closing(self.connect()) as db, db:
                db.execute("INSERT INTO actions VALUES(?,?,?,?,?,?,?,'review',?,?,?)",
                           (op, spec.requestId, spec.kind, spec.profile, spec.revision,
                            _spec_digest(spec), digest(proof), expires, OWNER,
                            json.dumps(details) if details else None))
        except sqlite3.IntegrityError as exc:
            raise HTTPException(409, "此请求已登记，请先核对原操作状态") from exc
        log.info("operation=%s request=%s action=%s revision=%.12s state=review", op, spec.requestId, spec.kind, spec.revision)
        return {**self.read(op), "proof": proof, "impact": impact}

    def row(self, op: str) -> sqlite3.Row:
        with closing(self.connect()) as db, db:
            record = db.execute("SELECT * FROM actions WHERE id=?", (op,)).fetchone()
        if record is None:
            raise HTTPException(404, "未找到操作记录，请核对方案与历史记录，切勿重复提交")
        return record

    def saved_layout(self, profile: str, conversation: str) -> list[dict]:
        if not self.path.exists():
            return []
        with closing(self.connect()) as db:
            rows = db.execute("""
                SELECT result FROM actions WHERE kind='body' AND status='done' AND profile=?
                 AND json_extract(result, '$._chatSavedLayout.conversationId')=?
                ORDER BY rowid DESC LIMIT ?
            """, (profile, conversation, chat_saved_layout.LIMIT)).fetchall()
        return [item for row in rows
                for item in json.loads(row["result"])[chat_saved_layout.RESULT_KEY]["records"]]

    @staticmethod
    def _public_result(result: dict | None) -> dict | None:
        if result is None or set(result) in ({"_mergePlan"}, {"_sharedSource"}):
            return None
        return {k: v for k, v in result.items() if k not in (chat_saved_layout.RESULT_KEY, "_mergePlan", "_sharedSource")}

    def read(self, op: str) -> dict:
        row = self.row(op)
        if row["status"] == "review" and row["expires"] <= time.time():
            self.change(op, "expired")
            row = self.row(op)
        status = row["status"]
        if status == "running" and row["owner"] != OWNER:
            status = "unknown"
        return {"id": op, "requestId": row["request_id"], "profile": row["profile"],
                "kind": row["kind"], "revision": row["revision"], "status": status,
                "expiresAt": row["expires"], "result": self._public_result(json.loads(row["result"])) if row["result"] else None}

    def change(self, op: str, status: str, result: dict | None = None, previous: str = "review") -> bool:
        with closing(self.connect()) as db, db:
            extra = " AND expires>?" if status == "running" else ""
            args = (status, json.dumps(result) if result is not None else None, OWNER, op, previous)
            changed = db.execute(
                "UPDATE actions SET status=?,result=?,owner=? WHERE id=? AND status=?" + extra,
                args + ((time.time(),) if extra else ()),
            ).rowcount
        if changed:
            log.info("operation=%s state=%s", op, status)
        return bool(changed)

    def checkpoint_import(self, op: str, result: dict) -> None:
        """Keep only aggregate acknowledged counts for interrupted ES appends."""
        with closing(self.connect()) as db, db:
            changed = db.execute(
                "UPDATE actions SET result=? WHERE id=? AND kind='import' AND status='running' AND owner=?",
                (json.dumps(result), op, OWNER),
            ).rowcount
        if not changed:
            raise RuntimeError("找不到当前追加导入的执行回执")

    def checked(self, op: str, proof: str) -> sqlite3.Row:
        row = self.row(op)
        if not hmac.compare_digest(row["proof"], digest(proof)):
            raise HTTPException(403, "无法核对确认凭据，请重新审阅")
        return row

    def reject(self, op: str, body: Rejection) -> dict:
        self.checked(op, body.proof)
        self.change(op, "rejected")
        return self.read(op)

    def confirm(self, op: str, proof: str, request: str, file: UploadFile | None,
                prepare, execute) -> dict:
        with ExitStack() as staging:
            return self._confirm(op, proof, request, file, prepare, execute, staging)

    def _confirm(self, op, proof, request, file, prepare, execute, staging):
        row = self.checked(op, proof)
        try:
            spec = adapter.validate_json(request)
            same = hmac.compare_digest(row["params"], _spec_digest(spec))
            staged = isinstance(spec, ImportRows) and (spec.archiveToken or spec.uploadToken)
            if not same or (isinstance(spec, ImportRows) and not staged) != (file is not None):
                raise HTTPException(409, "操作参数已变化，原确认失效，请重新审阅")
            if row["status"] != "review":
                return self.read(op)
            if row["expires"] <= time.time():
                return self.read(op)
            if isinstance(spec, ImportRows) and file is not None:
                if file.filename != spec.filename or file_digest(file) != spec.sha256:
                    raise HTTPException(409, "文件与预检时不一致，请重新选择")
            if isinstance(spec, ImportRows) and spec.uploadToken and not spec.archiveToken:
                if not self.uploads:
                    raise HTTPException(409, "此服务无法读取暂存文件，请重新选择")
                file, _ = staging.enter_context(self.uploads.open(spec.profile, spec.uploadToken,
                                                                 filename=spec.filename, digest=spec.sha256))
            prepare(spec, file)
        except (ValidationError, HTTPException) as exc:
            self.change(op, "changed")
            if isinstance(exc, ValidationError):
                raise HTTPException(400, "执行参数无效，请重新审阅") from exc
            raise
        job = {"jobId": op[:12]} if isinstance(spec, Generate) else None
        if not self.change(op, "running", job):
            return self.read(op)
        try:
            private = json.loads(row["result"]) if row["result"] else {}
            if isinstance(spec, SaveSharedBindings) and "_sharedSource" in private:
                result = execute(spec, file, op, expected_shared_source=private["_sharedSource"])
            elif "_mergePlan" in private:
                result = execute(spec, file, op, expected_plan=private["_mergePlan"])
            else:
                result = execute(spec, file, op)
        except Exception as exc:
            if isinstance(spec, SaveSharedBindings) and isinstance(exc, HTTPException) and exc.status_code == 409:
                self.change(op, "changed", {"message": exc.detail}, "running")
                raise
            if isinstance(spec, ImportRows) and isinstance(exc, HTTPException) and isinstance(exc.detail, dict):
                partial = exc.detail.get("partialWrite")
                not_written = exc.detail.get("notWritten")
                if partial is True or not_written is True or exc.detail.get("appendCheck") is True:
                    self.change(op, "changed" if not_written else "failed", exc.detail, "running")
                    raise
            self.change(op, "failed", job, "running")
            raise
        if not job:
            self.change(op, "done", {k: v for k, v in result.items() if k not in ("conversionIssues", "archive")}, "running")
            return {**self.read(op), "result": self._public_result(result)}
        return self.read(op)

    def router(self, prepare, execute, *, execute_generate=None):
        router = APIRouter(prefix="/api/operations")

        @router.post("/review", response_model=Review)
        def review(spec: Spec):
            if isinstance(spec, ImportRows) and spec.mergeFields is not None:
                raise HTTPException(400, "合并更新请提交文件核对变化")
            target = prepare(spec, None)
            private = {}
            impact = impact_of(spec, target, private=private)
            if isinstance(spec, SaveSharedBindings):
                prepare(spec, None)  # the real-data preview must still describe this revision
            if isinstance(spec, ImportRows) and spec.archiveToken:
                try:
                    archive = self.archives.get(spec.archiveToken, spec.archive_binding)
                    summary = archive.summary
                    reused = archive.reusable_rows(spec.mapping, spec.recreate)
                    if reused:
                        impact.append(f"已核实 {reused} 行，本次处理 {archive.pending_rows} 行")
                except ValueError as exc:
                    raise HTTPException(409, str(exc)) from exc
                impact.append(f"ZIP　共 {summary['rows']} 行；完全对齐 {summary['full']} 个，"
                              f"部分对齐 {summary['partial']} 个，跳过 {summary['skipped']} 个条目")
            return self.create(spec, impact, private=private)

        @router.post("/discard-archive")
        def discard_archive(token: str = Form(...)):
            self.archives.discard(token)
            return {"ok": True}

        @router.get("/{op}", response_model=Receipt)
        def receipt(op: str):
            return self.read(op)

        @router.post("/{op}/reject", response_model=Receipt)
        def reject(op: str, body: Rejection):
            return self.reject(op, body)

        @router.post("/{op}/confirm", response_model=Receipt)
        def confirm(op: str, http: Request, response: Response, proof: str = Form(...),
                    request: str = Form(...), file: UploadFile | None = File(None)):
            def perform(spec, supplied, action, **kwargs):
                if execute_generate and isinstance(spec, Generate):
                    return execute_generate(spec, action, http, response)
                return execute(spec, supplied, action, **kwargs)

            return self.confirm(op, proof, request, file, prepare, perform)

        return router
