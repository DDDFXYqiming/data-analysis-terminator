"""Independent local review drafts. Sources are immutable and never served as active files."""

import csv
import hashlib
import json
import logging
import re
import shutil
import sqlite3
from collections.abc import Callable
from contextlib import closing
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path
from typing import Literal
from urllib.parse import quote
from uuid import uuid4
from zipfile import BadZipFile

from fastapi import APIRouter, BackgroundTasks, Form, Header, HTTPException, UploadFile, Response
from pydantic import BaseModel, Field

from terminator.api.report_recognition import recognition_router, recognition_table
from terminator.analysis.metrics.standalone.archive_rollforward_series import handoff_anchor
from terminator.report_fragments import FragmentPlan, FragmentReview, candidates, project
from terminator.report_history import archive_continuation, archive_month, read_manifest
from terminator.report_materials import EvidenceTable, inspect_material, months
from terminator.report_period_facts import PeriodFacts, fact_lines, period_values, read_fact_attachment
from terminator.report_profile_handoff import (
    HandoffCreated,
    HandoffRequest,
    HandoffReview,
    StaticEvidenceAttachment,
    StaticEvidenceSource,
    date_columns,
    comparable_store_complaints,
    eligible_fragments,
    handoff_schema,
    handoff_modules,
    profile_plan,
    seed_rows,
    static_heading_markers,
)
from terminator.report_reading import read_report, safe_picture
from terminator.render.raster_evidence import raster_bytes
from terminator.report_reconciliation import (
    TrialDecision,
    TrialFields,
    TrialInput,
    TrialPeriod,
    TrialReview,
    TRIAL_REUSE_VERSION,
    comparisons,
    compute,
    field_candidates,
    source_rate,
    suggest,
    trial_fields_for,
)
from terminator.report_store_review import (
    FILE_ALIASES,
    StoreAdopt,
    StoreOutcome,
    StoreReview,
    StoreRun,
    compute_ranking,
    historical,
    source_tables,
    unique_labels,
)
from terminator.report_trial_work import (
    DraftTrialRun, TrialAbandoned, TrialRunControl, cancel_run, read_run, start_run, trial_run_table,
)
from terminator.report_trend_review import TrendConfig, TrendDecision, TrendReview, table_points, trial_points
from terminator.report_trend_review import sources as trend_sources

logger = logging.getLogger(__name__)


class ArchiveBasis(BaseModel):
    name: str
    profile: str
    month: str
    next_month: str
    generated_at: str


class ReadingSummary(BaseModel):
    id: str
    name: str
    digest: str
    created: str
    archive: ArchiveBasis | None = None


class ReadingBlock(BaseModel):
    position: str
    kind: str
    original: str
    text: str
    rows: list[list[str]]
    image: str
    level: int
    note: str
    emphasis: list[str] = []


class PeriodMaterial(BaseModel):
    id: str
    name: str
    month: str
    tables: list[EvidenceTable]


class PeriodReport(BaseModel):
    month: str
    key: str
    scope: str | None = Field(None, max_length=500)


class PairedReport(ReadingSummary):
    suggested_months: list[str]


class SavedDecision(BaseModel):
    status: Literal["confirmed", "skipped", "pending"]
    month: str = ""
    basis: str = ""
    note: str = Field("", max_length=2000)
    stale: bool = False


class DecisionEdit(BaseModel):
    status: Literal["confirmed", "pending", "skipped"]
    month: str = ""
    note: str = Field("", max_length=2000)
    revision: int = Field(ge=0)


class AdviceRecord(BaseModel):
    action: Literal["retain", "requirement", "skip"]
    author: Literal["unknown", "human", "model", "mixed"] = "unknown"
    month: str
    evidence: int | None = None
    requirement: str = Field("", max_length=800)
    review_month: str = ""
    review_evidence: str = Field("", max_length=800)


class AdviceEdit(AdviceRecord):
    revision: int = Field(ge=0)


class JudgmentEdit(BaseModel):
    action: Literal["retain", "reject", "adopt", "revise"]
    note: str = Field(max_length=800)
    candidate: str = Field("", max_length=800)
    acknowledge_rate_conflict: bool = False
    suggestion_id: str = Field("", pattern=r"^(?:[a-f0-9]{32})?$")
    revision: int = Field(ge=0)


class JudgmentHistoryEdit(BaseModel):
    action: Literal["undo", "redo"]
    source: int = Field(ge=0)
    revision: int = Field(ge=0)


class JudgmentRecord(BaseModel):
    action: Literal["retain", "reject", "adopt", "revise"]
    note: str
    candidate: str
    month: str
    basis: str
    current_rate: str = ""
    prior_rate: str = ""
    rate_conflict: bool = False
    stale: bool = False
    ai_assisted: bool = False


class JudgmentEvidence(BaseModel):
    month: str
    current_rate: str = ""
    prior_rate: str = ""
    comparable: bool = False
    status: Literal["ready", "pending", "changed"]


class ArchiveImpactItem(BaseModel):
    id: str
    group: Literal["figures","judgments","scope","missing"]
    title: str
    detail: str
    state: Literal["pending","handled","disclosed","context"]
    target: Literal["fragments","advice","trial","periods"]
    source: int | None = None
    fragment: str = ""


class ArchiveImpactView(BaseModel):
    revision: int
    from_month: str
    to_month: str
    items: list[ArchiveImpactItem]


class AdviceReview(BaseModel):
    revision: int
    records: dict[int, AdviceRecord]
    evidence: JudgmentEvidence | None = None
    judgments: dict[int, JudgmentRecord] = {}
    undo_source: int | None = None
    redo_source: int | None = None


class ReportReview(ReadingSummary):
    blocks: list[ReadingBlock]
    confirmed: list[int]
    materials: list[str]
    evidence: list[PeriodMaterial] = []
    periods: dict[str, PairedReport] = {}
    suggested_months: list[str] = []
    revision: int = 0
    decisions: dict[int, SavedDecision] = {}
    scopes: dict[str, str] = {}
    period_facts: dict[str, PeriodFacts] = {}


def source_months(name, blocks):
    return months(name + " " + " ".join(b["text"] for b in blocks if b["level"]))


def review_router(
    directory: Path, profile_root: Path | None = None, build_profile: Callable | None = None,
    *, outputs_root: Path | None = None, batch_gate=None,
) -> APIRouter:
    router = APIRouter(prefix="/api/report-reviews")

    def connect():
        directory.mkdir(exist_ok=True, parents=True)
        db = sqlite3.connect(directory / "reviews.sqlite3")
        db.row_factory = sqlite3.Row
        db.execute("""CREATE TABLE IF NOT EXISTS reviews (
            id TEXT PRIMARY KEY,name TEXT,digest TEXT,created TEXT,
            original BLOB,blocks TEXT,confirmed TEXT)""")
        db.execute("""CREATE TABLE IF NOT EXISTS materials (
            draft TEXT,name TEXT,digest TEXT,original BLOB,PRIMARY KEY (draft,digest))""")
        db.execute("""CREATE TABLE IF NOT EXISTS period_materials (
            draft TEXT,digest TEXT,month TEXT,tables TEXT,PRIMARY KEY (draft,digest))""")
        db.execute("""CREATE TABLE IF NOT EXISTS period_reports (
            draft TEXT,month TEXT,report TEXT,PRIMARY KEY (draft,month),UNIQUE(draft,report))""")
        db.execute("""CREATE TABLE IF NOT EXISTS review_decisions (
            draft TEXT PRIMARY KEY,revision INTEGER NOT NULL,items TEXT NOT NULL DEFAULT '{}')""")
        db.execute("""CREATE TABLE IF NOT EXISTS period_scopes (
            draft TEXT,month TEXT,scope TEXT,PRIMARY KEY (draft,month))""")
        db.execute("""CREATE TABLE IF NOT EXISTS review_fragments (
            draft TEXT PRIMARY KEY, plan TEXT NOT NULL)""")
        db.execute("""CREATE TABLE IF NOT EXISTS review_advice (
            draft TEXT,source INTEGER,record TEXT,PRIMARY KEY(draft,source))""")
        db.execute("""CREATE TABLE IF NOT EXISTS review_trials (
            draft TEXT PRIMARY KEY, payload TEXT NOT NULL, inputs TEXT NOT NULL)""")
        db.execute("""CREATE TABLE IF NOT EXISTS review_store_trials (
            draft TEXT PRIMARY KEY, payload TEXT NOT NULL, basis TEXT NOT NULL)""")
        db.execute("""CREATE TABLE IF NOT EXISTS review_trends (
            draft TEXT PRIMARY KEY, payload TEXT NOT NULL, basis TEXT NOT NULL)""")
        db.execute("""CREATE TABLE IF NOT EXISTS review_handoffs (
            draft TEXT PRIMARY KEY, profile TEXT NOT NULL, rows INTEGER NOT NULL)""")
        db.execute("""CREATE TABLE IF NOT EXISTS archive_reviews (
            name TEXT PRIMARY KEY, draft TEXT NOT NULL UNIQUE, basis TEXT NOT NULL)""")
        db.execute("""CREATE TABLE IF NOT EXISTS archive_judgments (
            draft TEXT, source INTEGER, month TEXT, record TEXT, PRIMARY KEY (draft,source,month))""")
        db.execute("""CREATE TABLE IF NOT EXISTS archive_judgment_steps (
            draft TEXT, month TEXT, seq INTEGER, source INTEGER, before TEXT, after TEXT NOT NULL,
            applied INTEGER NOT NULL, PRIMARY KEY (draft,month,seq))""")
        recognition_table(db)
        trial_run_table(db)
        from terminator.report_archive_orders import table as archive_delivery_table
        archive_delivery_table(db)
        db.execute("""CREATE TABLE IF NOT EXISTS review_period_facts (
            draft TEXT NOT NULL, month TEXT NOT NULL, name TEXT NOT NULL, digest TEXT NOT NULL,
            facts TEXT NOT NULL, PRIMARY KEY(draft,month))""")
        return db

    def archived_basis(db, key):
        row = db.execute("SELECT basis FROM archive_reviews WHERE draft=?", (key,)).fetchone()
        return json.loads(row["basis"]) if row else None

    def state(db, key):
        row = db.execute("SELECT revision,items FROM review_decisions WHERE draft=?", (key,)).fetchone()
        return (row["revision"], json.loads(row["items"])) if row else (0, {})

    def bump(db, key):
        db.execute(
            """INSERT INTO review_decisions (draft,revision) VALUES (?,1)
                    ON CONFLICT(draft) DO UPDATE SET revision=revision+1""",
            (key,),
        )

    def fingerprint(db, key, month, *, include_facts=True):
        if not month:
            return ""
        report = db.execute(
            "SELECT report FROM period_reports WHERE draft=? AND month=?", (key, month)
        ).fetchone()
        evidence = db.execute(
            "SELECT digest FROM period_materials WHERE draft=? AND month=? ORDER BY digest", (key, month)
        )
        scope = db.execute(
            "SELECT scope FROM period_scopes WHERE draft=? AND month=?", (key, month)
        ).fetchone()
        value = [
            report["report"] if report else "",
            scope["scope"] if scope else "",
            *[m["digest"] for m in evidence],
        ]
        if include_facts:
            additional = db.execute("SELECT digest FROM review_period_facts WHERE draft=? AND month=?",(key,month)).fetchone()
            if additional:
                value.append({"period_facts":additional["digest"]})
        return hashlib.sha256(json.dumps(value).encode()).hexdigest()

    def archive_facts(db,key,archive):
        if not archive:
            return {}
        result={}
        for month in (archive["month"],archive["next_month"]):
            original=db.execute("""SELECT r.blocks FROM period_reports p JOIN reviews r ON r.id=p.report
                                   WHERE p.draft=? AND p.month=?""",(key,month)).fetchone()
            actual=db.execute("SELECT name,facts FROM review_period_facts WHERE draft=? AND month=?",(key,month)).fetchone()
            attachment={"name":actual["name"],"values":json.loads(actual["facts"])} if actual else None
            result[month]=period_values(json.loads(original["blocks"]) if original else [],attachment,month)
        return result

    def effective(db, key, original, changes):
        decisions = {i: SavedDecision(status="confirmed") for i in original}
        cache = {}
        for index, raw in changes.items():
            d = SavedDecision.model_validate(raw)
            if d.status == "confirmed" and d.month:
                if d.month not in cache:
                    cache[d.month] = fingerprint(db, key, d.month)
                d.stale = d.basis != cache[d.month]
            decisions[int(index)] = d
        return decisions

    @router.get("")
    def reviews() -> list[ReadingSummary]:
        with closing(connect()) as db:
            return [
                ReadingSummary(id=row["id"], name=row["name"], digest=row["digest"], created=row["created"],
                               archive=json.loads(row["basis"]) if row["basis"] else None)
                for row in db.execute(
                    """SELECT r.id,r.name,r.digest,r.created,a.basis FROM reviews r
                       LEFT JOIN archive_reviews a ON r.id=a.draft ORDER BY r.created DESC"""
                )
            ]

    @router.get("/{key}")
    def review(key: str) -> ReportReview:
        with closing(connect()) as db:
            db.execute("BEGIN")
            row = db.execute(
                "SELECT id,name,digest,created,blocks,confirmed FROM reviews WHERE id=?", (key,)
            ).fetchone()
            if not row:
                raise HTTPException(404, "核对草稿不存在")
            blocks = json.loads(row["blocks"])
            archive = archived_basis(db, key)
            revision, changes = state(db, key)
            decisions = effective(db, key, json.loads(row["confirmed"]), changes)
            return ReportReview(
                id=key,
                archive=archive,
                period_facts=archive_facts(db,key,archive),
                revision=revision,
                decisions=decisions,
                scopes={
                    m["month"]: m["scope"]
                    for m in db.execute("SELECT month,scope FROM period_scopes WHERE draft=?", (key,))
                },
                name=row["name"],
                digest=row["digest"],
                created=row["created"],
                blocks=blocks,
                confirmed=sorted(i for i, d in decisions.items() if d.status == "confirmed" and not d.stale),
                periods={
                    m["month"]: PairedReport(
                        **m, suggested_months=source_months(m["name"], json.loads(m["blocks"]))
                    )
                    for m in db.execute(
                        """SELECT p.month,r.id,r.name,r.digest,r.created,r.blocks FROM period_reports p
                    JOIN reviews r ON r.id=p.report WHERE p.draft=? ORDER BY p.month""",
                        (key,),
                    )
                },
                evidence=[
                    PeriodMaterial(
                        id=m["digest"], name=m["name"], month=m["month"], tables=json.loads(m["tables"])
                    )
                    for m in db.execute(
                        """SELECT m.name,p.digest,p.month,p.tables FROM period_materials p
                          JOIN materials m ON m.draft=p.draft AND m.digest=p.digest WHERE p.draft=? ORDER BY p.month,m.name""",
                        (key,),
                    )
                ],
                suggested_months=source_months(row["name"], blocks),
                materials=[
                    f"{m['name']} · {m['digest'][:8]}"
                    for m in db.execute("SELECT name,digest FROM materials WHERE draft=?", (key,))
                ],
            )

    def build_review(name: str, data: bytes) -> ReportReview:
        if not data:
            raise HTTPException(422, "文件为空，请重新选择报告")
        if len(data) > 10_000_000:
            raise HTTPException(413, "报告超过 10 MB，请拆分或压缩图片")
        try:
            blocks = read_report(name, data)
        except Exception as exc:
            logger.info("Report reading rejected: %s", type(exc).__name__)
            raise HTTPException(
                422,
                "无法识别：请检查文件是否损坏、加密或内容过长，另存为普通 DOCX 或 UTF-8 Markdown、HTML 后重试",
            ) from exc
        return ReportReview(
            id=uuid4().hex,
            name=name,
            digest=hashlib.sha256(data).hexdigest(),
            created=datetime.now(timezone.utc).isoformat(),  # noqa: UP017 - Python 3.10
            blocks=blocks,
            confirmed=[],
            materials=[],
            suggested_months=source_months(name, blocks),
        )

    def insert_review(db, draft, data):
        db.execute("INSERT INTO reviews VALUES (?,?,?,?,?,?,?)",
                   (draft.id, draft.name, draft.digest, draft.created, data, json.dumps([b.model_dump() for b in draft.blocks], ensure_ascii=False), "[]"))

    @router.post("")
    def recognize(report: UploadFile) -> ReportReview:
        data = report.file.read(10_000_001)
        name = Path((report.filename or "").replace(chr(92), "/")).name
        draft = build_review(name, data)
        with closing(connect()) as db, db:
            insert_review(db, draft, data)
        logger.info("Report review saved id=%s blocks=%d", draft.id, len(draft.blocks))
        return draft

    @router.post("/from-archive/{name}")
    def continue_archive(name: str) -> ReportReview:
        if outputs_root is None or not re.fullmatch(r"report_[0-9A-Za-z_-]+", name):
            raise HTTPException(404, "归档不存在")
        source_dir = outputs_root / name
        if not source_dir.is_dir() or source_dir.is_symlink():
            raise HTTPException(404, "归档不存在")
        if (source_dir / "manifest.json").is_symlink():
            raise HTTPException(422, "此归档没有可安全读取的清单")
        manifest = read_manifest(source_dir) or {}
        next_month, source = archive_continuation(source_dir, manifest)
        if source is None:
            raise HTTPException(422, "此归档缺少明确的统计月或唯一可读取的原件，仍可查看文件")
        basis = ArchiveBasis(name=name, profile=manifest["profile"], month=archive_month(manifest["report_month"]),
                             next_month=next_month, generated_at=str(manifest.get("generated_at", "")))
        try:
            with source.open("rb") as stream:
                data = stream.read(10_000_001)
        except OSError as exc:
            raise HTTPException(422, "读不到归档原件，仍可查看归档文件") from exc
        digest = hashlib.sha256(data).hexdigest()
        def find_existing(db):
            return db.execute(
                """SELECT r.id,r.digest,a.basis FROM archive_reviews a JOIN reviews r ON a.draft=r.id WHERE a.name=?""",
                (name,),
            ).fetchone()

        with closing(connect()) as db:
            existing = find_existing(db)
        draft = None if existing else build_review(source.name, data)
        # Concurrent requests converge on one draft without touching the original.
        with closing(connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            existing = existing or find_existing(db)
            if existing:
                if existing["digest"] != digest or json.loads(existing["basis"]) != basis.model_dump():
                    raise HTTPException(409, "归档内容或期间已变化，保留原草稿，请从草稿列表继续")
                key = existing["id"]
                logger.info("Archive review resumed archive=%s draft=%s month=%s", name, key, next_month)
            else:
                key = draft.id
                insert_review(db, draft, data)
                db.execute("INSERT INTO archive_reviews VALUES (?,?,?)", (name, key, basis.model_dump_json()))
                db.execute("INSERT INTO period_reports VALUES (?,?,?)", (key, basis.month, key))
                logger.info("Archive review saved archive=%s draft=%s month=%s", name, key, next_month)
        return review(key)

    @router.get("/{key}/archive-original", response_model=None)
    def archive_original(key: str, download: bool = False) -> dict[str, str] | Response:
        with closing(connect()) as db:
            basis = archived_basis(db, key)
            row = db.execute("SELECT name,digest FROM reviews WHERE id=?", (key,)).fetchone()
        if not basis or not row or outputs_root is None:
            raise HTTPException(404, "此草稿没有关联归档")
        directory = outputs_root / basis["name"]
        manifest = {}
        if directory.is_dir() and not directory.is_symlink() and not (directory / "manifest.json").is_symlink():
            manifest = read_manifest(directory) or {}
        _, source = archive_continuation(directory, manifest)
        status = "missing"
        data = b""
        if source is not None:
            try:
                with source.open("rb") as stream:
                    data = stream.read(10_000_001)
                same = (source.name == row["name"] and manifest.get("profile") == basis["profile"]
                        and archive_month(manifest.get("report_month")) == basis["month"]
                        and str(manifest.get("generated_at", "")) == basis["generated_at"]
                        and hashlib.sha256(data).hexdigest() == row["digest"])
                status = "available" if same else "changed"
            except OSError:
                pass
        logger.info("Archive original checked draft=%s archive=%s status=%s", key, basis["name"], status)
        if not download:
            return {"status": status}
        if status != "available":
            raise HTTPException(409 if status == "changed" else 404, "原件已变化或不可用，不用其他产物替代")
        return Response(data, media_type="application/octet-stream", headers={
            "Content-Disposition": "attachment; filename*=UTF-8''" + quote(row["name"], safe=""),
            "Cache-Control": "no-store",
            "X-Content-Type-Options": "nosniff",
        })

    def validate_month(month: str):
        if not re.fullmatch(r"20[0-9]{2}-(0[1-9]|1[0-2])", month):
            raise HTTPException(422, "请选择 YYYY-MM 格式的报告月份")

    @router.put("/{key}/periods")
    def pair_report(key: str, req: PeriodReport) -> ReportReview:
        validate_month(req.month)
        with closing(connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            if not all(
                db.execute("SELECT 1 FROM reviews WHERE id=?", (k,)).fetchone() for k in (key, req.key)
            ):
                raise HTTPException(404, "核对草稿不存在")
            archive = archived_basis(db, key)
            if archive:
                base_month = archive["month"]
                if (req.key == key) != (req.month == base_month):
                    raise HTTPException(422, "归档成稿和统计月为固定依据，不能移动或替换")
            db.execute("DELETE FROM period_reports WHERE draft=? AND report=?", (key, req.key))
            db.execute(
                "INSERT INTO period_reports VALUES (?,?,?) ON CONFLICT(draft,month) DO UPDATE SET report=excluded.report",
                (key, req.month, req.key),
            )
            if req.scope is not None:
                db.execute(
                    """INSERT INTO period_scopes VALUES (?,?,?) ON CONFLICT(draft,month)
                           DO UPDATE SET scope=excluded.scope""",
                    (key, req.month, req.scope.strip()),
                )
            bump(db, key)
        return review(key)

    def allowed_fact_month(db,key,month):
        archive=archived_basis(db,key)
        if not archive or month not in (archive["month"],archive["next_month"]):
            raise HTTPException(422,"只能补充本续做草稿的归档期或本期口径")

    @router.put("/{key}/period-facts/{month}")
    def attach_period_facts(key: str, month: str, material: UploadFile, revision: int=Form(...)) -> ReportReview:
        validate_month(month)
        name = Path((material.filename or "").replace(chr(92), "/")).name
        raw = material.file.read(256_001)
        if not raw or len(raw)>256_000:
            raise HTTPException(422,"口径表应为单期汇总且小于 256 KB")
        try:
            values = read_fact_attachment(name,raw,month)
        except ValueError as exc:
            raise HTTPException(422,str(exc)) from exc
        except Exception as exc:
            logger.info("Historical period facts could not be read type=%s",type(exc).__name__)
            raise HTTPException(422,"无法读取口径表，请检查文件") from exc
        digest=hashlib.sha256(raw).hexdigest()
        with closing(connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            allowed_fact_month(db,key,month)
            current,_=state(db,key)
            check_revision(current,revision)
            existing=db.execute("SELECT digest FROM review_period_facts WHERE draft=? AND month=?",(key,month)).fetchone()
            if not existing or existing["digest"]!=digest:
                db.execute("""INSERT INTO review_period_facts VALUES (?,?,?,?,?) ON CONFLICT(draft,month)
                              DO UPDATE SET name=excluded.name,digest=excluded.digest,facts=excluded.facts""",
                           (key,month,name,digest,json.dumps(values,ensure_ascii=False)))
                bump(db,key)
        logger.info("Historical period facts recorded draft=%s month=%s facts=%d",key,month,len(values))
        return review(key)

    @router.delete("/{key}/period-facts/{month}")
    def detach_period_facts(key: str, month: str, revision: int) -> ReportReview:
        validate_month(month)
        with closing(connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            allowed_fact_month(db,key,month)
            current,_=state(db,key)
            check_revision(current,revision)
            if db.execute("DELETE FROM review_period_facts WHERE draft=? AND month=?", (key,month)).rowcount:
                bump(db,key)
        return review(key)

    @router.post("/{key}/materials")
    def supplement(key: str, material: UploadFile, month: str = Form("")) -> ReportReview:
        name = Path((material.filename or "").replace(chr(92), "/")).name
        if Path(name).suffix.lower() not in (".csv", ".xlsx", ".zip", ".png", ".jpg", ".jpeg"):
            raise HTTPException(422, "请选择 CSV、XLSX、ZIP 或 PNG、JPEG 原图")
        data = material.file.read(10_000_001)
        if not data or len(data) > 10_000_000:
            raise HTTPException(422, "材料为空或超过 10 MB")
        tables = []
        if not month and Path(name).suffix.lower() in (".png",".jpg",".jpeg") and not safe_picture(data):
            raise HTTPException(422, "原图必须为 2 MB 以内可安全读取的 PNG 或 JPEG，且不超过 800 万像素")
        if month:
            validate_month(month)
            if Path(name).suffix.lower() not in (".csv", ".xlsx", ".zip"):
                raise HTTPException(422, "请选择 CSV、XLSX 或 ZIP 明细")
            try:
                tables = inspect_material(name, data)
            except (UnicodeError, csv.Error, BadZipFile) as exc:
                raise HTTPException(422, "明细文件损坏或编码不支持，请另存为 UTF-8 CSV 或普通 XLSX") from exc
            except ValueError as exc:
                raise HTTPException(422, str(exc)) from exc
            except Exception as exc:
                logger.info("Historical material rejected: %s", type(exc).__name__)
                raise HTTPException(422, "无法读取明细文件，请检查格式") from exc
        digest = hashlib.sha256(data).hexdigest()
        with closing(connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            if not db.execute("SELECT 1 FROM reviews WHERE id=?", (key,)).fetchone():
                raise HTTPException(404, "核对草稿不存在")
            if db.execute(
                "SELECT 1 FROM period_materials WHERE draft=? AND digest=?", (key, digest)
            ).fetchone():
                raise HTTPException(409, "此数据文件已经添加，可以调整归属或先移除")
            if (
                not db.execute("SELECT 1 FROM materials WHERE draft=? AND digest=?", (key, digest)).fetchone()
                and db.execute("SELECT COUNT(*) FROM materials WHERE draft=?", (key,)).fetchone()[0] >= 10
            ):
                raise HTTPException(422, "每份草稿最多补充 10 份材料")
            db.execute(
                "INSERT OR IGNORE INTO materials VALUES (?,?,?,?)",
                (key, name, digest, data),
            )
            if month:
                db.execute(
                    "INSERT INTO period_materials VALUES (?,?,?,?)",
                    (key, digest, month, json.dumps([t.model_dump() for t in tables], ensure_ascii=False)),
                )
            bump(db, key)
        logger.info("Historical material saved draft=%s month=%s tables=%d", key, month, len(tables))
        return review(key)

    @router.put("/{key}/materials/{digest}")
    def move_material(key: str, digest: str, month: str = Form(...)) -> ReportReview:
        validate_month(month)
        with closing(connect()) as db, db:
            if not db.execute(
                "UPDATE period_materials SET month=? WHERE draft=? AND digest=?", (month, key, digest)
            ).rowcount:
                raise HTTPException(404, "明细附件不存在")
            bump(db, key)
        return review(key)

    @router.delete("/{key}/materials/{digest}")
    def remove_material(key: str, digest: str) -> ReportReview:
        with closing(connect()) as db, db:
            if not db.execute(
                "DELETE FROM period_materials WHERE draft=? AND digest=?", (key, digest)
            ).rowcount:
                raise HTTPException(404, "明细附件不存在")
            db.execute("DELETE FROM materials WHERE draft=? AND digest=?", (key, digest))
            bump(db, key)
        logger.info("Historical material removed draft=%s", key)
        return review(key)

    def check_revision(server, expected):
        if server != expected:
            raise HTTPException(409, "草稿在别处更新，重新读取并核对决定后再提交")

    @router.put("/{key}/decisions/{index}")
    def decide(key: str, index: int, edit: DecisionEdit) -> ReportReview:
        if edit.month:
            validate_month(edit.month)
        with closing(connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT blocks FROM reviews WHERE id=?", (key,)).fetchone()
            if not row:
                raise HTTPException(404, "核对草稿不存在")
            blocks = json.loads(row["blocks"])
            if not 0 <= index < len(blocks) or (blocks[index]["note"] and edit.status == "confirmed"):
                raise HTTPException(422, "只能确认已识别的内容")
            revision, changes = state(db, key)
            check_revision(revision, edit.revision)
            changes[str(index)] = SavedDecision(
                status=edit.status,
                month=edit.month,
                note=edit.note,
                basis=fingerprint(db, key, edit.month) if edit.status == "confirmed" else "",
            ).model_dump()
            bump(db, key)
            db.execute(
                "UPDATE review_decisions SET items=? WHERE draft=?",
                (json.dumps(changes, ensure_ascii=False), key),
            )
        logger.info("Historical review decision saved draft=%s item=%d status=%s", key, index, edit.status)
        return review(key)

    def fragment_blocks(db, key):
        row = db.execute("SELECT blocks FROM reviews WHERE id=?", (key,)).fetchone()
        if not row:
            raise HTTPException(404, "核对草稿不存在")
        return json.loads(row["blocks"])

    @router.get("/{key}/fragments")
    def fragments(key: str) -> FragmentReview:
        with closing(connect()) as db:
            db.execute("BEGIN")
            blocks = fragment_blocks(db, key)
            found = candidates(blocks)
            rev, _ = state(db, key)
            row = db.execute("SELECT plan FROM review_fragments WHERE draft=?", (key,)).fetchone()
            saved = json.loads(row["plan"]) if row else {}
            plan = FragmentPlan(**saved, revision=rev)
            return FragmentReview(**plan.model_dump(), candidates=found, preview=project(blocks, found, plan))

    @router.put("/{key}/fragments")
    def save_fragments(key: str, plan: FragmentPlan) -> FragmentReview:
        if plan.next_month:
            validate_month(plan.next_month)
        with closing(connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            blocks = fragment_blocks(db, key)
            rev, _ = state(db, key)
            check_revision(rev, plan.revision)
            found = candidates(blocks)
            by_id = {f.id: f for f in found}
            if any(fid not in by_id for fid in plan.decisions | plan.values):
                raise HTTPException(422, "片段与原文不对应，请重开核对")
            for fid, value in plan.values.items():
                d = plan.decisions.get(fid)
                if len(value) > 36 or (value and (not d or d.kind != "metric" or not d.confirmed)):
                    raise HTTPException(422, "只能给已确认的结果引用填写对照值")
            try:
                project(blocks, found, plan)
            except ValueError as exc:
                raise HTTPException(422, str(exc)) from exc
            db.execute(
                """INSERT INTO review_fragments VALUES (?,?) ON CONFLICT(draft)
                       DO UPDATE SET plan=excluded.plan""",
                (key, plan.model_dump_json(exclude={"revision"})),
            )
            bump(db, key)
        logger.info("Historical fragments reconciled draft=%s fragments=%d", key, len(plan.decisions))
        return fragments(key)

    def judgment_evidence(db, key):
        archive = archived_basis(db, key)
        if not archive:
            return None, ""
        previous, current = archive["month"], archive["next_month"]
        trial = db.execute("SELECT payload,inputs FROM review_trials WHERE draft=?", (key,)).fetchone()
        evidence = JudgmentEvidence(month=current, status="pending")
        if not trial:
            return evidence, ""
        saved = json.loads(trial["payload"])
        inputs = json.loads(trial["inputs"])
        if any(inputs.get(m) != fingerprint(db, key, m) for m in (previous, current)):
            evidence.status = "changed"
            return evidence, ""
        periods = {p["month"]: p for p in saved.get("periods", [])}
        past = periods.get(previous, {}).get("orders") or {}
        latest = periods.get(current, {}).get("orders") or {}
        def verified_rate(result):
            value = result.get("rate")
            return value if isinstance(value, str) and re.fullmatch(r"\d{1,3}(?:\.\d+)?", value) else ""

        evidence.current_rate = verified_rate(latest)
        evidence.prior_rate = verified_rate(past)
        scopes = {r["month"]: r["scope"].strip() for r in db.execute(
            "SELECT month,scope FROM period_scopes WHERE draft=?", (key,)
        )}
        evidence.comparable = bool(evidence.current_rate and evidence.prior_rate
                                   and scopes.get(previous,"") == scopes.get(current,""))
        if not evidence.current_rate or saved.get("decision") != "orders":
            return evidence, ""
        evidence.status = "ready"
        tied = [current, [inputs[m] for m in (previous,current)], saved["fields"], latest, past]
        overrides = {m: saved.get("period_columns", {})[m] for m in (previous, current)
                     if m in saved.get("period_columns", {})}
        if overrides:
            tied.append(overrides)
        return evidence, hashlib.sha256(json.dumps(tied, sort_keys=True).encode()).hexdigest()

    def judgment_basis(basis, advice):
        if not basis or advice.get("action") != "retain":
            return ""
        related = [basis, advice.get("author"), advice.get("month"), advice.get("evidence")]
        return hashlib.sha256(json.dumps(related).encode()).hexdigest()

    def eligible_judgments(db, key, confirmed, source_month):
        evidence, basis = judgment_evidence(db, key)
        if not evidence or not basis:
            return {}
        result = {}
        for row in db.execute(
            """SELECT j.source,j.record,a.record AS advice FROM archive_judgments j
               JOIN review_advice a ON j.draft=a.draft AND j.source=a.source
               WHERE j.draft=? AND j.month=?""", (key, evidence.month)
        ):
            if row["source"] not in confirmed:
                continue
            item = JudgmentRecord.model_validate_json(row["record"])
            advice = json.loads(row["advice"])
            if advice.get("month") == source_month and item.basis == judgment_basis(basis, advice):
                result[row["source"]] = (item, advice)
        return result

    def step_for(db, key, month, undo):
        order = "DESC" if undo else "ASC"
        return db.execute(
            f"""SELECT seq,source,before,after FROM archive_judgment_steps
                WHERE draft=? AND month=? AND applied=? ORDER BY seq {order} LIMIT 1""",
            (key, month, int(undo)),
        ).fetchone()

    def write_judgment(db, key, index, month, record):
        if record is None:
            db.execute("DELETE FROM archive_judgments WHERE draft=? AND source=? AND month=?", (key,index,month))
        else:
            db.execute(
                """INSERT INTO archive_judgments VALUES (?,?,?,?) ON CONFLICT(draft,source,month)
                   DO UPDATE SET record=excluded.record""", (key,index,month,record),
            )

    def judgment_step_source(step, basis, records):
        if step and basis:
            source = step["source"]
            if JudgmentRecord.model_validate_json(step["after"]).basis == judgment_basis(basis, records.get(source, {})):
                return source
        return None

    def read_advice(db,key):
        if not db.execute("SELECT 1 FROM reviews WHERE id=?", (key,)).fetchone():
            raise HTTPException(404, "核对草稿不存在")
        revision, _ = state(db, key)
        items = db.execute("SELECT source,record FROM review_advice WHERE draft=?", (key,))
        records = {r["source"]: json.loads(r["record"]) for r in items}
        evidence, basis = judgment_evidence(db, key)
        judgments = {}
        undo = redo = None
        if evidence:
            for row in db.execute("SELECT source,record FROM archive_judgments WHERE draft=? AND month=?",
                                  (key, evidence.month)):
                item = JudgmentRecord.model_validate_json(row["record"])
                item.stale = item.basis != judgment_basis(basis, records.get(row["source"], {}))
                judgments[row["source"]] = item
            undo = judgment_step_source(step_for(db,key,evidence.month,True),basis,records)
            redo = judgment_step_source(step_for(db,key,evidence.month,False),basis,records)
        return AdviceReview(revision=revision, records=records, judgments=judgments, evidence=evidence,
                            undo_source=undo, redo_source=redo)

    @router.get("/{key}/advice")
    def get_advice(key: str) -> AdviceReview:
        with closing(connect()) as db:
            db.execute("BEGIN")
            return read_advice(db,key)

    @router.put("/{key}/advice/{index}/judgment")
    def save_judgment(key: str, index: int, edit: JudgmentEdit) -> AdviceReview:
        note, candidate = edit.note.strip(), edit.candidate.strip()
        if not note or (edit.action != "retain" and not candidate):
            raise HTTPException(422, "请填写本期复核说明及这次决定对应的内容")
        with closing(connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            revision, _ = state(db, key)
            check_revision(revision, edit.revision)
            row = db.execute("SELECT record FROM review_advice WHERE draft=? AND source=?", (key, index)).fetchone()
            advice = json.loads(row["record"]) if row else {}
            if edit.suggestion_id:
                available = db.execute("""SELECT 1 FROM historical_recognition
                    WHERE draft=? AND token=? AND revision=? AND status='available'""",
                    (f"{key}/judgment/{index}",edit.suggestion_id,revision)).fetchone()
                if edit.action!="adopt" or not available:
                    raise HTTPException(409,"建议已撤回或证据已变，未保存本期决定")
            archive = archived_basis(db,key)
            if not archive or advice.get("month") != archive["month"] or advice.get("action") != "retain":
                raise HTTPException(422, "请先登记归档月的历史原话和来源")
            evidence, basis = judgment_evidence(db, key)
            if not evidence or not basis:
                raise HTTPException(422, "请先用本期明细试算并确认按订单号去重")
            declared = re.findall(r"投诉率\s*(?:为|是|：|:)?\s*(\d{1,3}(?:\.\d+)?)\s*[%％]", candidate)
            conflict = edit.action in ("adopt","revise") and any(
                Decimal(value) != Decimal(evidence.current_rate) for value in declared
            )
            if conflict and not edit.acknowledge_rate_conflict:
                raise HTTPException(422, "文字中的明确投诉率与本期试算不一致，请修正或说明后明确保留")
            record = JudgmentRecord(action=edit.action, note=note, candidate=candidate if edit.action!="retain" else "",
                                    month=evidence.month, basis=judgment_basis(basis,advice), current_rate=evidence.current_rate,
                                    prior_rate=evidence.prior_rate if evidence.comparable else "", rate_conflict=conflict,
                                    ai_assisted=bool(edit.suggestion_id))
            old = db.execute("SELECT record FROM archive_judgments WHERE draft=? AND source=? AND month=?",
                             (key,index,evidence.month)).fetchone()
            before = old["record"] if old else None
            after = record.model_dump_json()
            if before != after:
                db.execute("DELETE FROM archive_judgment_steps WHERE draft=? AND month=? AND applied=0",
                           (key,evidence.month))
                seq = db.execute("SELECT COALESCE(MAX(seq),0)+1 FROM archive_judgment_steps WHERE draft=? AND month=?",
                                 (key,evidence.month)).fetchone()[0]
                db.execute("INSERT INTO archive_judgment_steps VALUES (?,?,?,?,?,?,1)",
                           (key,evidence.month,seq,index,before,after))
                db.execute("DELETE FROM archive_judgment_steps WHERE draft=? AND month=? AND seq<=?",
                           (key,evidence.month,seq-40))
                write_judgment(db,key,index,evidence.month,after)
                bump(db,key)
        logger.info("Historical judgment saved draft=%s source=%d period=%s action=%s", key,index,evidence.month,edit.action)
        return get_advice(key)

    @router.post("/{key}/advice/judgment-history")
    def step_judgment(key: str, edit: JudgmentHistoryEdit) -> AdviceReview:
        undo = edit.action == "undo"
        with closing(connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            revision, _ = state(db, key)
            check_revision(revision, edit.revision)
            evidence, basis = judgment_evidence(db,key)
            step = step_for(db,key,evidence.month,undo) if evidence else None
            row = db.execute("SELECT record FROM review_advice WHERE draft=? AND source=?", (key, edit.source)).fetchone()
            records = {edit.source: json.loads(row["record"])} if row else {}
            if not step or judgment_step_source(step,basis,records) != edit.source:
                raise HTTPException(409, "没有可回放的同一版判断；旧证据不会作为本期决定恢复")
            now = db.execute("SELECT record FROM archive_judgments WHERE draft=? AND source=? AND month=?",
                             (key,edit.source,evidence.month)).fetchone()
            if (now["record"] if now else None) != step["after" if undo else "before"]:
                raise HTTPException(409, "判断已被其他操作修改，请重开后查看")
            write_judgment(db,key,edit.source,evidence.month,step["before" if undo else "after"])
            db.execute("UPDATE archive_judgment_steps SET applied=? WHERE draft=? AND month=? AND seq=?",
                       (int(not undo),key,evidence.month,step["seq"]))
            bump(db,key)
        logger.info("Historical judgment history draft=%s source=%d period=%s action=%s", key,edit.source,evidence.month,edit.action)
        return get_advice(key)

    @router.put("/{key}/advice/{index}")
    def save_advice(key: str, index: int, edit: AdviceEdit) -> AdviceReview:
        validate_month(edit.month)
        if edit.review_month:
            validate_month(edit.review_month)
            if edit.review_month <= edit.month:
                raise HTTPException(422, "复核应在原话所属月份之后")
        if edit.action == "requirement" and not edit.requirement.strip():
            raise HTTPException(422, "请填写待确认的分析要求")
        if edit.review_evidence.strip() and not edit.review_month:
            raise HTTPException(422, "请先选择复核月份，再填写该期依据")
        with closing(connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            blocks = fragment_blocks(db, key)
            if (
                not 0 <= index < len(blocks)
                or blocks[index]["rows"]
                or blocks[index]["image"]
                or blocks[index]["note"]
            ):
                raise HTTPException(422, "请选择可读的原文段落")
            if edit.evidence is not None and not 0 <= edit.evidence < len(blocks):
                raise HTTPException(422, "关联证据不在本草稿中")
            revision, _ = state(db, key)
            check_revision(revision, edit.revision)
            edit.requirement = edit.requirement.strip() if edit.action == "requirement" else ""
            if edit.action != "retain":
                edit.review_evidence = ""
                edit.review_month = ""
            db.execute(
                """INSERT INTO review_advice VALUES (?,?,?) ON CONFLICT(draft,source)
                       DO UPDATE SET record=excluded.record""",
                (key, index, edit.model_dump_json(exclude={"revision"})),
            )
            bump(db, key)
        logger.info("Historical advice review saved draft=%s block=%d action=%s", key, index, edit.action)
        return get_advice(key)

    def period_table_columns(db, key):
        tables = {}
        for material in db.execute("SELECT month,tables FROM period_materials WHERE draft=?", (key,)):
            for table in json.loads(material["tables"]):
                if table["rows"]:
                    tables.setdefault(material["month"], []).append(set(table["columns"]))
        return tables

    def trial_context(db, key):
        if not db.execute("SELECT 1 FROM reviews WHERE id=?", (key,)).fetchone():
            raise HTTPException(404, "核对草稿不存在")
        cols = set()
        for m in db.execute("SELECT tables FROM period_materials WHERE draft=?", (key,)):
            for table in json.loads(m["tables"]):
                cols.update(table["columns"])
        months = [
            m["month"]
            for m in db.execute(
                """
          SELECT month FROM period_reports WHERE draft=? UNION SELECT month FROM period_materials WHERE draft=? ORDER BY month
        """,
                (key, key),
            )
        ]
        inputs = {month: fingerprint(db, key, month) for month in months}
        rev, _ = state(db, key)
        return rev, sorted(cols), inputs

    @router.get("/{key}/trial")
    def get_trial(key: str) -> TrialReview:
        with closing(connect()) as db:
            db.execute("BEGIN")
            revision, columns, inputs = trial_context(db, key)
            row = db.execute("SELECT payload,inputs FROM review_trials WHERE draft=?", (key,)).fetchone()
            saved = json.loads(row["payload"]) if row else {}
            return TrialReview(
                revision=revision,
                columns=columns,
                suggested=suggest(columns),
                period_candidates={m: field_candidates(set().union(*sets))
                                   for m, sets in period_table_columns(db,key).items()},
                stale=bool(row and json.loads(row["inputs"]) != inputs),
                period_facts=archive_facts(db,key,archived_basis(db,key)),
                **saved,
            )

    def trial_input(req: TrialInput):
        if any(len({m.order,m.status,m.complaint}) != 3 for m in [req,*req.period_columns.values()]):
            raise HTTPException(422, "每期请选择三列不同的订单号、状态和投诉标记")
        if not req.cancelled.strip() or not req.flagged.strip():
            raise HTTPException(422, "请填写取消和投诉对应的实际值")

    def calculate_trial(key: str, req: TrialInput, job: TrialRunControl, *, require_current: bool) -> TrialReview:
        with closing(connect()) as db:
            db.execute("BEGIN")
            revision, _, inputs = trial_context(db, key)
            check_revision(revision, req.revision)
            fields = TrialFields.model_validate(req.model_dump())
            if not inputs or len(inputs) > 12:
                raise HTTPException(422, "请先配对材料，一次最多试算 12 期")
            if not req.period_columns.keys() <= period_table_columns(db,key).keys():
                raise HTTPException(422, "逐期映射必须对应本草稿有明细的期间")
            overrides = {m:v.model_dump() for m,v in req.period_columns.items()
                         if any(getattr(fields,k) != value for k,value in v.model_dump().items())}
            archive = archived_basis(db, key)
            base = fields.model_dump()
            saved = db.execute("SELECT payload,inputs FROM review_trials WHERE draft=?", (key,)).fetchone()
            old = json.loads(saved["payload"]) if saved else {}
            old_inputs = json.loads(saved["inputs"]) if saved else {}
            order_inputs = {month:fingerprint(db,key,month,include_facts=False) for month in inputs}
            old_order_inputs = old.get("order_inputs",old_inputs)
            previous = {p["month"]:p for p in old.get("periods", [])} if old.get("reuse_version")==TRIAL_REUSE_VERSION else {}
            frozen = {}
            for month in inputs:
                effective = {**base, **overrides.get(month,{})}
                if month in previous and old_order_inputs.get(month)==order_inputs[month] and trial_fields_for(old,month)==effective:
                    continue
                original = db.execute(
                    """SELECT r.name,r.blocks FROM period_reports p JOIN reviews r ON r.id=p.report
                                       WHERE p.draft=? AND p.month=?""",
                    (key, month),
                ).fetchone()
                data = db.execute(
                    """SELECT m.name,m.original FROM period_materials p
                                  JOIN materials m ON m.draft=p.draft AND m.digest=p.digest
                                  WHERE p.draft=? AND p.month=? ORDER BY m.name,m.digest""",
                    (key, month),
                )
                frozen[month] = (original, [(row["name"], row["original"]) for row in data], effective)
        # Never retain a SQLite read transaction during parsing, or cancel's write
        # can wait behind the very work that it is trying to stop.
        results, reused = [], []
        scanned_rows = 0
        processed_rows = 0
        for month in inputs:
            if month not in frozen:
                job.progress("复用当期已核材料", month, processed_rows, force=True)
                results.append(TrialPeriod.model_validate(previous[month]))
                reused.append(month)
                continue
            original, data, effective = frozen[month]
            current_rows = 0
            def collect_progress(rows):
                nonlocal current_rows
                current_rows = rows
                job.progress("读取明细", month, processed_rows+rows)
            job.progress("读取明细", month, processed_rows, force=True)
            result = compute(
                month, original["name"] if original else "",
                source_rate(json.loads(original["blocks"])) if original else "", data,
                TrialFields.model_validate(effective), require_source=not archive or month != archive["next_month"],
                progress=collect_progress,
            )
            results.append(result)
            scanned_rows += result.input_rows
            processed_rows += current_rows
        if require_current and archive:
            current = next((p for p in results if p.month==archive["next_month"]), None)
            if not current or not current.orders or not current.orders.denominator:
                issues = "；".join(current.issues) if current else "缺少续做期附件"
                raise HTTPException(422, issues or "续做期没有可核实的有效订单")
        comparisons(results)
        payload = {
            "fields": base, "periods": [r.model_dump() for r in results], "decision": "pending",
            "reuse_version": TRIAL_REUSE_VERSION, "reused_periods": reused, "order_inputs":order_inputs,
        }
        if overrides:
            payload["period_columns"] = overrides
        job.progress("核对并提交", "", processed_rows, force=True)
        with closing(connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            actual, _, actual_inputs = trial_context(db, key)
            check_revision(actual, req.revision)
            if inputs != actual_inputs:
                raise HTTPException(409, "试算期间材料已更改，请重算")
            job.finish(db)
            db.execute(
                """INSERT INTO review_trials VALUES (?,?,?) ON CONFLICT(draft) DO UPDATE
                       SET payload=excluded.payload,inputs=excluded.inputs""",
                (key, json.dumps(payload, ensure_ascii=False), json.dumps(inputs)),
            )
            bump(db, key)
        logger.info("Historical trial calculated draft=%s periods=%d rows=%d reused=%d",
                    key,len(results)-len(reused),scanned_rows,len(reused))
        return get_trial(key)

    def execute_trial_run(key: str, req: TrialInput, token: str, *, synchronous: bool = False) -> TrialReview | None:
        job = TrialRunControl(connect,key,token)
        try:
            return calculate_trial(key,req,job,require_current=not synchronous)
        except TrialAbandoned as exc:
            logger.info("Historical trial stopped without result draft=%s run=%s", key,token)
            if synchronous:
                raise HTTPException(409, "本次试算已取消、超时或被替换，未写入结果") from exc
        except HTTPException as exc:
            job.fail(str(exc.detail))
            if synchronous:
                raise
        except Exception as exc:
            logger.warning("Historical trial could not read data draft=%s type=%s",key,type(exc).__name__)
            job.fail("明细未读完或试算失败；未写入本次结果，可用原附件重新读取。")
            if synchronous:
                raise
        return None

    def require_trial_draft(db,key):
        if not db.execute("SELECT 1 FROM reviews WHERE id=?", (key,)).fetchone():
            raise HTTPException(404, "核对草稿不存在")

    @router.get("/{key}/trial/run")
    def trial_run_state(key: str) -> DraftTrialRun:
        with closing(connect()) as db:
            require_trial_draft(db,key)
            return read_run(db,key)

    def claim_trial(key: str, req: TrialInput) -> tuple[DraftTrialRun, bool]:
        trial_input(req)
        signature = hashlib.sha256(json.dumps(req.model_dump(),sort_keys=True).encode()).hexdigest()
        with closing(connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            require_trial_draft(db,key)
            actual, _ = state(db,key)
            check_revision(actual,req.revision)
            return start_run(db,key,signature)

    @router.post("/{key}/trial")
    def run_trial(key: str, req: TrialInput) -> TrialReview:
        # Existing manual clients still get a synchronous result or error, but
        # never bypass the same global/draft lease or atomic cancellation guard.
        job, created = claim_trial(key,req)
        if not created:
            raise HTTPException(409, "本草稿已有正在运行的试算")
        result = execute_trial_run(key,req,job.id,synchronous=True)
        assert result is not None
        return result

    @router.post("/{key}/trial/run", status_code=202)
    def start_trial_run(key: str, req: TrialInput, background: BackgroundTasks) -> DraftTrialRun:
        job, created = claim_trial(key,req)
        if created:
            background.add_task(execute_trial_run,key,req,job.id)
            logger.info("Historical trial started draft=%s run=%s",key,job.id)
        return job

    @router.post("/{key}/trial/run/{token}/cancel")
    def stop_trial_run(key: str, token: str) -> DraftTrialRun:
        with closing(connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            require_trial_draft(db,key)
            job = cancel_run(db,key,token)
        logger.info("Historical trial cancel requested draft=%s run=%s status=%s",key,token,job.status)
        return job

    @router.put("/{key}/trial")
    def decide_trial(key: str, req: TrialDecision) -> TrialReview:
        with closing(connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            rev, _, inputs = trial_context(db, key)
            check_revision(rev, req.revision)
            row = db.execute("SELECT payload,inputs FROM review_trials WHERE draft=?", (key,)).fetchone()
            if not row:
                raise HTTPException(422, "还没有试算结果")
            if inputs != json.loads(row["inputs"]):
                raise HTTPException(409, "原始材料或口径变化，请重算后再确认")
            payload = json.loads(row["payload"])
            archive = archived_basis(db, key)
            relevant = [p for p in payload["periods"] if not archive or p["month"] == archive["next_month"]]
            if req.model in {"orders", "rows"} and (
                not relevant or not all(p.get(req.model) and p[req.model]["denominator"] for p in relevant)
            ):
                raise HTTPException(422, "本期明细无法核查，不能确认" if archive else "仍有期间无法核查，不能确认跨期口径")
            payload["decision"] = req.model
            db.execute(
                "UPDATE review_trials SET payload=? WHERE draft=?",
                (json.dumps(payload, ensure_ascii=False), key),
            )
            bump(db, key)
        logger.info("Historical trial decision saved draft=%s choice=%s", key, req.model)
        return get_trial(key)

    @router.get("/{key}/stores")
    def get_stores(key: str) -> StoreReview:
        with closing(connect()) as db:
            db.execute("BEGIN")
            blocks = fragment_blocks(db, key)
            revision, columns, inputs = trial_context(db, key)
            row = db.execute("SELECT payload,basis FROM review_store_trials WHERE draft=?", (key,)).fetchone()
            saved = json.loads(row["payload"]) if row else {}
            month = (saved.get("config") or {}).get("month")
            return StoreReview(
                revision=revision,
                columns=columns,
                sources=source_tables(blocks),
                periods=list(inputs),
                suggested={k: columns[i] for k, i in unique_labels(columns, FILE_ALIASES).items()},
                stale=bool(month and (inputs.get(month, "") != row["basis"])),
                **saved,
            )

    @router.post("/{key}/stores")
    def run_stores(key: str, req: StoreRun) -> StoreReview:
        validate_month(req.original_month)
        if req.month:
            validate_month(req.month)
            if not req.mapping:
                raise HTTPException(422, "请映射该期附件的门店、订单号、营业天数和订单状态")
            required = (req.mapping.store, req.mapping.order, req.mapping.days, req.mapping.status)
            if len(set(required)) != 4 or not req.mapping.cancelled.strip():
                raise HTTPException(422, "请选择四个不同的字段并填写取消状态值")
        with closing(connect()) as db:
            db.execute("BEGIN")
            blocks = fragment_blocks(db, key)
            rev, _, inputs = trial_context(db, key)
            check_revision(rev, req.revision)
            try:
                original = historical(blocks, req.original, req.original_columns)
            except ValueError as exc:
                raise HTTPException(422, str(exc)) from exc
            data = db.execute(
                """SELECT m.name,m.original FROM period_materials p
                           JOIN materials m ON m.draft=p.draft AND m.digest=p.digest
                           WHERE p.draft=? AND p.month=? ORDER BY m.name,m.digest""",
                (key, req.month),
            )
            result = (
                compute_ranking(req.month, ((r["name"], r["original"]) for r in data), req.mapping, req.sort)
                if req.month
                else ([], [], [], 0)
            )
            rows, facts, issues, read = result
            outcome = StoreOutcome(
                original=original,
                computed=rows,
                total=sum(r.orders for r in rows),
                facts=facts,
                issues=issues,
                read=read,
            )
        payload = {"config": req.model_dump(), "outcome": outcome.model_dump(), "adopted": "pending"}
        basis = inputs.get(req.month, "")
        with closing(connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            current, _ = state(db, key)
            check_revision(current, req.revision)
            db.execute(
                """INSERT INTO review_store_trials VALUES(?,?,?) ON CONFLICT(draft) DO UPDATE SET
                          payload=excluded.payload,basis=excluded.basis""",
                (key, json.dumps(payload, ensure_ascii=False), basis),
            )
            bump(db, key)
        logger.info(
            "Historical store ranking calculated draft=%s month=%s read=%d stores=%d",
            key,
            req.month,
            read,
            len(rows),
        )
        return get_stores(key)

    @router.put("/{key}/stores")
    def adopt_stores(key: str, req: StoreAdopt) -> StoreReview:
        with closing(connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            rev, _, inputs = trial_context(db, key)
            check_revision(rev, req.revision)
            row = db.execute("SELECT payload,basis FROM review_store_trials WHERE draft=?", (key,)).fetchone()
            if not row:
                raise HTTPException(422, "请先核对原表的列")
            saved = json.loads(row["payload"])
            if req.choice == "computed":
                if row["basis"] != inputs.get(saved["config"]["month"], ""):
                    raise HTTPException(409, "附件版本改变，请重新试算")
                if not saved["outcome"]["computed"] or saved["outcome"]["issues"]:
                    raise HTTPException(422, "没有可采用的重排结果")
            saved["adopted"] = req.choice
            db.execute(
                "UPDATE review_store_trials SET payload=? WHERE draft=?",
                (json.dumps(saved, ensure_ascii=False), key),
            )
            bump(db, key)
        return get_stores(key)

    def trend_trial(db, key, inputs):
        row = db.execute("SELECT payload,inputs FROM review_trials WHERE draft=?", (key,)).fetchone()
        if not row or json.loads(row["inputs"]) != inputs:
            return {}, ""
        data = json.loads(row["payload"])
        if data.get("decision") not in {"orders", "rows"}:
            return {}, ""
        return data, hashlib.sha256((row["payload"] + row["inputs"]).encode()).hexdigest()

    @router.get("/{key}/trend")
    def get_trend(key: str) -> TrendReview:
        with closing(connect()) as db:
            db.execute("BEGIN")
            blocks = fragment_blocks(db, key)
            rev, _, inputs = trial_context(db, key)
            _, current = trend_trial(db, key, inputs)
            row = db.execute("SELECT payload,basis FROM review_trends WHERE draft=?", (key,)).fetchone()
            saved = json.loads(row["payload"]) if row else {}
            stale = bool(
                row and (saved.get("config") or {}).get("mode") == "trial" and current != row["basis"]
            )
            return TrendReview(
                revision=rev,
                sources=trend_sources(blocks),
                trial_available=bool(current),
                stale=stale,
                **saved,
            )

    @router.post("/{key}/trend")
    def build_trend(key: str, req: TrendConfig) -> TrendReview:
        validate_month(req.original_month)
        with closing(connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            blocks = fragment_blocks(db, key)
            rev, _, inputs = trial_context(db, key)
            check_revision(rev, req.revision)
            image = req.image
            if image is not None and (not 0 <= image < len(blocks) or blocks[image]["kind"] != "图片"):
                raise HTTPException(422, "原图位置不在此报告中")
            basis = ""
            try:
                if req.mode == "image":
                    if image is None:
                        raise ValueError("请选择只读原图")
                    points = []
                elif req.mode == "table":
                    points = table_points(blocks, req)
                else:
                    raw, basis = trend_trial(db, key, inputs)
                    if not raw:
                        raise ValueError("请先完成并确认可回查的投诉率试算")
                    points = trial_points(raw)
                    req.unit = "%"
                if points and not any(p.value is not None for p in points):
                    raise ValueError("当前没有任何可核实的数值，可先保留原图")
            except ValueError as exc:
                raise HTTPException(422, str(exc)) from exc
            payload = {
                "config": req.model_dump(),
                "points": [p.model_dump() for p in points],
                "decision": "pending",
            }
            db.execute(
                """INSERT INTO review_trends VALUES (?,?,?) ON CONFLICT(draft) DO UPDATE
                          SET payload=excluded.payload,basis=excluded.basis""",
                (key, json.dumps(payload, ensure_ascii=False), basis),
            )
            bump(db, key)
        logger.info("Historical trend built draft=%s mode=%s points=%d", key, req.mode, len(points))
        return get_trend(key)

    @router.put("/{key}/trend")
    def decide_trend(key: str, req: TrendDecision) -> TrendReview:
        with closing(connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            rev, _, inputs = trial_context(db, key)
            check_revision(rev, req.revision)
            row = db.execute("SELECT payload,basis FROM review_trends WHERE draft=?", (key,)).fetchone()
            if not row:
                raise HTTPException(422, "请先预览趋势")
            saved = json.loads(row["payload"])
            if req.choice == "image" and saved["config"]["image"] is None:
                raise HTTPException(422, "没有可保留的原图")
            if req.choice == "series":
                if not saved["points"]:
                    raise HTTPException(422, "只有原图，不能确认数值")
                if saved["config"]["mode"] == "trial" and trend_trial(db, key, inputs)[1] != row["basis"]:
                    raise HTTPException(409, "试算来源已变化，请重新核对")
            saved["decision"] = req.choice
            db.execute(
                "UPDATE review_trends SET payload=? WHERE draft=?",
                (json.dumps(saved, ensure_ascii=False), key),
            )
            bump(db, key)
        return get_trend(key)

    def evidence_metadata(db,key,blocks):
        sources = [StaticEvidenceSource(index=i,position=b["position"],kind=b["kind"],
                                        image=bool(b["image"]),limitation=b["note"])
                   for i,b in enumerate(blocks) if not b["level"] and (b["image"] or b["note"])]
        attachments = [StaticEvidenceAttachment(id=r["digest"],name=r["name"])
                       for r in db.execute("SELECT digest,name FROM materials WHERE draft=? ORDER BY name,digest",(key,))
                       if Path(r["name"]).suffix.lower() in (".png",".jpg",".jpeg")]
        return sources, attachments

    def retain_evidence(db,key,view,blocks,choices):
        allowed = {s.index for s in view.static_sources}
        attachments = {a.id:a.name for a in view.static_attachments}
        if not choices.keys() <= allowed:
            raise HTTPException(422, "只可保留此草稿中列出的历史证据")
        kept = {}
        images = 0
        for index,choice in choices.items():
            if choice == "text":
                kept[index] = {}
                continue
            if choice == "image":
                raster, label = blocks[index]["image"], "原文内嵌图（静态）"
            elif choice in attachments:
                row = db.execute("SELECT original FROM materials WHERE draft=? AND digest=?", (key,choice)).fetchone()
                raster = safe_picture(row["original"]) if row else ""
                label = "人工补图："+attachments[choice]
            else:
                raise HTTPException(422, "补图须来自此草稿的已上传图片")
            if raster_bytes(raster) is None:
                raise HTTPException(422, "该位置没有可安全保留的图片，请补图或保留原文")
            images += 1
            if images>8:
                raise HTTPException(422, "一份正式方案最多交接 8 个有界历史栅格图")
            kept[index] = {"raster":raster,"label":label}
        return kept

    @router.get("/{key}/archive-impact")
    def archive_impact(key: str) -> ArchiveImpactView:
        """Two views consume this read-only projection of the same saved evidence and decisions."""
        with closing(connect()) as db:
            db.execute("BEGIN")
            blocks=fragment_blocks(db,key)
            archive=archived_basis(db,key)
            if not archive:
                raise HTTPException(404,"仅归档续做草稿可查看两期变化")
            revision,_,inputs=trial_context(db,key)
            from_month,to_month=archive["month"],archive["next_month"]
            entries=[]
            def add(id,group,title,detail,state,target,source=None,fragment=""):
                entries.append(ArchiveImpactItem(id=id,group=group,title=title,detail=detail,
                                                state=state,target=target,source=source,fragment=fragment))
            raw_row=db.execute("SELECT payload,inputs FROM review_trials WHERE draft=?",(key,)).fetchone()
            saved=json.loads(raw_row["payload"]) if raw_row else {}
            fresh=bool(raw_row and json.loads(raw_row["inputs"])==inputs)
            periods={p["month"]:p for p in saved.get("periods",[]) if fresh}
            current=periods.get(to_month,{}).get("orders") or {}
            old=periods.get(from_month,{}).get("orders") or {}
            scope={r["month"]:r["scope"].strip() for r in db.execute("SELECT month,scope FROM period_scopes WHERE draft=?",(key,))}
            comparable=(scope.get(from_month,"")==scope.get(to_month,""))
            if current.get("denominator") and old.get("denominator") and comparable:
                diff=current["numerator"]-old["numerator"]
                add("trial-counts","figures","两期可核实的投诉订单变化",
                    f'{old["numerator"]:,} / {old["denominator"]:,} → {current["numerator"]:,} / {current["denominator"]:,}，投诉订单变化 {diff:+,} 单',
                    "context","trial")
            if not current.get("denominator"):
                add("order-trial","scope","本期订单证据待确认","请核对范围、实际列和附件，再试算确认；不引用过期数字。","pending","trial")
            elif saved.get("decision")!="orders":
                add("order-trial","scope","订单去重口径待确认","可看试算，但尚未确认用于本期正式订单数。","pending","trial")
            if not comparable:
                add("order-boundary","scope","两期登记范围不同","保留各期实际结果，不计算不可比较的环比。","disclosed","periods")
            facts=archive_facts(db,key,archive)
            before,now=facts.get(from_month),facts.get(to_month)
            if now:
                if now.response.status=="recorded" and before and before.response.status=="recorded":
                    if before.response.value!=now.response.value:
                        add("response-threshold","scope","首次响应时限变化",
                            f"{from_month} 原件/期间记录 {before.response.value} 分钟 → {to_month} 期间表 {now.response.value} 分钟；两期分别留存。",
                            "context","periods")
                elif now.response.status!="recorded":
                    add("response-threshold","scope","本期首次响应时限待核对",
                        "来源缺失或冲突。保留需核对状态，不用上期时限替代。","pending","periods")
                if now.callback.status!="recorded":
                    add("callback","missing","本期回访满意度缺少可核实依据",
                        "不填 0、不沿用上期；需要补对应期间回访依据，成品要如实披露。","disclosed","periods")
            plan_row=db.execute("SELECT plan FROM review_fragments WHERE draft=?",(key,)).fetchone()
            plan=json.loads(plan_row["plan"]) if plan_row else {}
            for f in candidates(blocks):
                d=plan.get("decisions",{}).get(f.id,{})
                # Only typed references/period tokens, not IDs, unclassified text, or every number.
                if f.kind not in {"period","metric"} and not d.get("confirmed"):
                    continue
                kind=d.get("kind",f.kind)
                if kind not in {"period","metric","fixed"}:
                    continue
                confirmed=bool(d.get("confirmed"))
                checked=confirmed and (kind=="fixed" or (plan.get("next_month")==to_month and fresh))
                detail=("已确认片段的核对口径，只有正式选中的绑定才更新本期" if checked and kind!="fixed"
                        else "已明确按原话保留，不自动替换"
                        if checked else "以原文位置核对是本期引用还是保留的历史或人工文字，不能按相同数字全文替换")
                add("fragment:"+f.id,"figures",f"{blocks[f.block]['position']} · {f.original}",detail,
                    "handled" if checked else "pending","fragments",f.block,f.id)
            advice=read_advice(db,key)
            for index,record in advice.records.items():
                if record.action!="retain" or record.month!=from_month:
                    continue
                judgment=advice.judgments.get(index)
                checked=bool(judgment and not judgment.stale)
                detail= (f"本期人工决定：{judgment.note}" if checked
                          else "依据已变化，重核原话与本期事实；旧人工正文不被改写。"
                          if judgment else "对照原话和本期证据，确认是否保留、修改或采纳建议。")
                add(f"judgment:{index}","judgments",blocks[index]["position"]+" · 本期经营判断",
                    detail,"handled" if checked else "pending","advice",index)
            return ArchiveImpactView(revision=revision,from_month=from_month,to_month=to_month,items=entries)

    def handoff_state(db, key):
        rev, cols, inputs = trial_context(db, key)
        row = db.execute("SELECT payload,inputs FROM review_trials WHERE draft=?", (key,)).fetchone()
        raw = json.loads(row["payload"]) if row and inputs == json.loads(row["inputs"]) else {}
        confirmed_orders = raw.get("decision") == "orders" and bool(raw.get("fields"))
        archive = archived_basis(db, key)
        future_month = archive["next_month"] if archive else None
        matches = [
            p["month"]
            for p in raw.get("periods", [])
            if p["orders"]
            and p["orders"]["denominator"]
            and (
                p["month"] == future_month if future_month else db.execute(
                    "SELECT 1 FROM period_reports WHERE draft=? AND month=? AND report=?", (key, p["month"], key)
                ).fetchone()
            )
        ]
        fields = {m:trial_fields_for(raw,m) for m in matches} if confirmed_orders else {}
        table_cols = period_table_columns(db,key)
        date_by_period = {m:date_columns(set.intersection(*table_cols[m])) for m in matches if m in table_cols}
        report = db.execute("SELECT original,blocks,confirmed FROM reviews WHERE id=?", (key,)).fetchone()
        blocks = json.loads(report["blocks"])
        _, changes = state(db, key)
        decisions = effective(db, key, json.loads(report["confirmed"]), changes)
        confirmed = sorted(i for i, d in decisions.items() if d.status == "confirmed" and not d.stale)
        existing = db.execute("SELECT profile,rows FROM review_handoffs WHERE draft=?", (key,)).fetchone()
        plan_row = db.execute("SELECT plan FROM review_fragments WHERE draft=?", (key,)).fetchone()
        fragment_decisions = json.loads(plan_row["plan"]).get("decisions", {}) if plan_row else {}
        chosen_stores = None
        store = db.execute("SELECT payload,basis FROM review_store_trials WHERE draft=?", (key,)).fetchone()
        if fields and store:
            content = json.loads(store["payload"])
            cfg = content.get("config") or {}
            mapping = cfg.get("mapping") or {}
            m = cfg.get("month")
            scoped = fields.get(m)
            if (
                scoped and content.get("adopted") == "computed"
                and inputs.get(m, "") == store["basis"]
                and mapping.get("order") == scoped["order"]
                and mapping.get("status") == scoped["status"]
                and mapping.get("cancelled", "").strip() == scoped["cancelled"].strip()
            ):
                chosen_stores = {**mapping, "month":m, "sort": cfg.get("sort", "orders")}
        trend = db.execute("SELECT payload,basis FROM review_trends WHERE draft=?", (key,)).fetchone()
        trend_ready = False
        if fields and trend:
            cfg = json.loads(trend["payload"])
            _, current = trend_trial(db, key, inputs)
            trend_ready = bool(
                current
                and trend["basis"] == current
                and cfg.get("decision") == "series"
                and (cfg.get("config") or {}).get("mode") == "trial"
            )
        judgments = eligible_judgments(db, key, confirmed, archive["month"]) if archive else {}
        static_sources, static_attachments = evidence_metadata(db,key,blocks)
        view = HandoffReview(
            revision=rev,
            ready=bool(fields and matches),
            fragments=eligible_fragments(blocks, confirmed, fragment_decisions),
            stores_ready=bool(chosen_stores),
            stores_month=chosen_stores["month"] if chosen_stores else "",
            trend_ready=trend_ready,
            judgment_count=len(judgments),
            periods=matches,
            date_fields=date_columns(cols),
            date_fields_by_period=date_by_period,
            fields_by_period=fields,
            module_steps=handoff_modules(),
            static_sources=static_sources,
            static_attachments=static_attachments,
            static_positions=[
                b["position"] for i, b in enumerate(blocks) if i in confirmed and not b["level"]
            ],
            pending=sum(i not in confirmed for i, _ in enumerate(blocks)),
            profile=existing["profile"] if existing else "",
        )
        return view, fields, blocks, confirmed, existing, fragment_decisions, chosen_stores, archive, judgments

    @router.get("/{key}/handoff")
    def inspect_handoff(key: str) -> HandoffReview:
        with closing(connect()) as db:
            db.execute("BEGIN")
            return handoff_state(db, key)[0]

    def archive_handoff_comparison(db,key,archive,req,stores,rows,fields):
        if not archive or req.month!=archive["next_month"] or not (req.include_trend or stores):
            return None,[]
        previous=archive["month"]
        scopes={r["month"]:r["scope"].strip() for r in db.execute("SELECT month,scope FROM period_scopes WHERE draft=?",(key,))}
        if scopes.get(previous,"")!=scopes.get(req.month,""):
            return None,[]
        _,_,inputs=trial_context(db,key)
        saved=db.execute("SELECT payload,inputs FROM review_trials WHERE draft=?",(key,)).fetchone()
        if not saved or json.loads(saved["inputs"])!=inputs:
            return None,[]
        trial=json.loads(saved["payload"])
        if trial["decision"]!="orders":
            return None,[]
        recovered={p["month"]:p["orders"] for p in trial["periods"] if p.get("orders") and p["orders"]["denominator"]}
        prior=recovered.get(previous)
        current=recovered.get(req.month)
        if not prior or not current:
            return None,[]
        comparison={"prior_month":previous,"current_month":req.month,"base":prior["denominator"],"converted":prior["numerator"]}
        if not stores:
            return comparison,[]
        prior_input=trial_fields_for(trial,previous)
        old=db.execute("""SELECT m.name,m.original FROM period_materials p
                         JOIN materials m ON m.draft=p.draft AND m.digest=p.digest
                         WHERE p.draft=? AND p.month=? ORDER BY m.name,m.digest""",(key,previous))
        try:
            old_rows=seed_rows(((r["name"],r["original"]) for r in old),prior_input,req.model_copy(update={"month":previous}),stores)
        except ValueError:
            return comparison,[]
        return comparison,comparable_store_complaints(old_rows,rows,prior_input,fields,prior,current)

    @router.post("/{key}/handoff")
    def create_handoff(key: str, req: HandoffRequest) -> HandoffCreated:
        if not profile_root or not build_profile:
            raise HTTPException(503, "当前无法写入常规方案目录")
        from terminator.api.profiles_io import write_profile
        from terminator.config.profile import clear_profile_caches, load_profile, read_profile
        from terminator.data import dataset

        validate_month(req.month)
        with closing(connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            view, fields, blocks, confirmed, existing, fragment_decisions, chosen_stores, archive, judgments = handoff_state(
                db, key
            )
            if existing:
                target = profile_root / existing["profile"]
                if not target.is_dir() or target.is_symlink():
                    raise HTTPException(409, "上次生成的方案已不在常规方案目录")
                try:
                    same_source = read_profile(str(target))["data"].get("history_origin") == key
                except Exception:
                    same_source = False
                if not same_source:
                    raise HTTPException(409, "该目录已不是从这份草稿创建的方案")
                return HandoffCreated(profile=existing["profile"], seed_rows=existing["rows"], reused=True)
            check_revision(view.revision, req.revision)
            fields = fields.get(req.month)
            if not view.ready or not fields:
                raise HTTPException(422, "请先配对原报告与同期明细，并确认按订单号去重的投诉率口径")
            if req.date_field not in view.date_fields_by_period.get(req.month, []):
                raise HTTPException(422, "订单日期列须在所选期间的每张有效明细表中都存在")
            if req.include_stores and (not chosen_stores or chosen_stores["month"] != req.month):
                raise HTTPException(422, "先确认未过期的门店重排；订单号、状态、取消值须与投诉试算相同")
            if req.include_trend and not view.trend_ready:
                raise HTTPException(422, "先确认未过期、来自同口径试算的趋势")
            if req.include_judgments and (not judgments or not req.keep_static or not archive or
                                          req.month != archive["next_month"]):
                raise HTTPException(422, "只可静态保留本期仍有效、原话已确认的人工决定")
            stores = chosen_stores if req.include_stores else None
            bound = {f.block for f in view.fragments if f.id in req.bindings}
            has_static = bool(req.static_evidence) or any(not blocks[i]["level"] and i not in bound for i in confirmed)
            if has_static and not req.keep_static:
                raise HTTPException(422, "尚未绑定的历史正文只能明确选择静态保留，不能冒充本期值")
            if bound.intersection(req.static_evidence):
                raise HTTPException(422, "同一处不能同时保留为历史静态证据并绑定本期值")
            retained = retain_evidence(db,key,view,blocks,req.static_evidence)
            name = "history_" + hashlib.sha256(key.encode()).hexdigest()[:16]
            target = profile_root / name
            if target.is_symlink():
                raise HTTPException(409, "方案名称已被占用")
            if target.exists():
                try:
                    stored = read_profile(str(target))["data"]
                    versions = dataset.versions(target, stored) if stored.get("history_origin") == key else []
                except Exception:
                    versions = []
                if not versions:
                    raise HTTPException(409, "方案名称已被占用")
                db.execute("INSERT INTO review_handoffs VALUES(?,?,?)", (key, name, versions[0].rows))
                return HandoffCreated(profile=name, seed_rows=versions[0].rows, reused=True)
            raw = db.execute(
                """SELECT m.name,m.original FROM period_materials p
                          JOIN materials m ON m.draft=p.draft AND m.digest=p.digest
                          WHERE p.draft=? AND p.month=? ORDER BY m.name,m.digest""",
                (key, req.month),
            )
            try:
                rows = seed_rows(((r["name"], r["original"]) for r in raw), fields, req, stores)
                prior_trend,store_comparison=archive_handoff_comparison(db,key,archive,req,stores,rows,fields)
                plan = profile_plan(req, fields, blocks, confirmed, name, fragment_decisions, stores,
                                    source_month=archive["month"] if archive else None,
                                    judgments=judgments if req.include_judgments else None,
                                    static_evidence=retained,
                                    period_context=fact_lines(archive_facts(db,key,archive)),prior_trend=prior_trend,
                                    store_comparison=store_comparison)
                parts = build_profile(plan, name)
                heading_markers = static_heading_markers(plan["chapters"])
                if heading_markers:
                    templates = parts["render"]["content_templates"]
                    templates.setdefault("chapter_summaries", {}).update(heading_markers)
            except ValueError as exc:
                raise HTTPException(422, str(exc)) from exc
            parts["report"]["outputs"]["docx"] = [{"key": "word", "filename": f"{name}.docx"}]
            parts["data"].update(
                history_origin=key,
                date_field="order_date",
                row_filters=[{"field": "order_status", "op": "ne", "value": fields["cancelled"].strip()}],
            )
            if stores:
                parts["data"]["business_rule_operating_units"]={"operating_days":"days"}
            if req.include_trend and prior_trend:
                parts["data"].update(handoff_anchor(parts["data"],plan["metrics"][0],prior_trend))
            created = False
            try:
                target.mkdir(parents=True, exist_ok=False)
                created = True
                write_profile(target, parts)
                clear_profile_caches()
                load_profile(str(target))
                dataset.publish_rows(
                    target,
                    parts["data"],
                    handoff_schema(stores),
                    lambda: (len(rows), iter(rows)),
                    replace=False,
                    expected=0,
                )
            except Exception as exc:
                if created:
                    shutil.rmtree(dataset.directory(target, parts["data"]), ignore_errors=True)
                    shutil.rmtree(target, ignore_errors=True)
                    clear_profile_caches()
                logger.info("Historical handoff failed draft=%s error=%s", key, type(exc).__name__)
                raise HTTPException(422, "未能创建常规方案或导入所选期间，草稿已保留") from exc
            db.execute("INSERT INTO review_handoffs VALUES(?,?,?)", (key, name, len(rows)))
            bump(db, key)
        logger.info("Historical handoff created draft=%s profile=%s rows=%d judgments=%d",
                    key, name, len(rows), len(judgments) if req.include_judgments else 0)
        return HandoffCreated(profile=name, seed_rows=len(rows), reused=False)

    @router.put("/{key}/confirmed")
    def confirm(key: str, confirmed: list[int], if_match: str | None = Header(None)) -> ReportReview:
        with closing(connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT blocks,confirmed FROM reviews WHERE id=?", (key,)).fetchone()
            if not row:
                raise HTTPException(404, "核对草稿不存在")
            revision, changes = state(db, key)
            check_revision(str(revision), if_match)
            if changes:
                raise HTTPException(409, "此草稿已有逐项决定，请逐项核对")
            blocks = json.loads(row["blocks"])
            if any(i < 0 or i >= len(blocks) or blocks[i]["note"] for i in confirmed):
                raise HTTPException(422, "只能确认已识别的内容")
            db.execute("UPDATE reviews SET confirmed=? WHERE id=?", (json.dumps(sorted(set(confirmed))), key))
            bump(db, key)
        return review(key)

    def suggestion_context(db,key,index):
        archive=archived_basis(db,key)
        blocks=fragment_blocks(db,key)
        if not archive or not 0<=index<len(blocks):
            raise HTTPException(422,"只能选择本续做草稿中的历史原话")
        original=blocks[index]
        if original["note"] or original["image"] or original["rows"] or original["kind"]=="代码示例":
            raise HTTPException(422,"只允许发送一段可读文字的去身份摘录")
        row=db.execute("SELECT record FROM review_advice WHERE draft=? AND source=?",(key,index)).fetchone()
        source=json.loads(row["record"]) if row else {}
        evidence,basis=judgment_evidence(db,key)
        if source.get("action")!="retain" or source.get("month")!=archive["month"] or not evidence or not basis:
            return original["text"],{}
        facts={"current_month":evidence.month,"current_rate":evidence.current_rate}
        if evidence.comparable:
            facts.update(prior_month=archive["month"],prior_rate=evidence.prior_rate)
        return original["text"],facts

    def delivery_context(db,key):
        from terminator.report_delivery_review import OrderFacts
        archive=archived_basis(db,key)
        if not archive or profile_root is None:
            raise HTTPException(404,"仅归档续做有指定本期正式交付")
        handoff=db.execute("SELECT profile FROM review_handoffs WHERE draft=?",(key,)).fetchone()
        if handoff is None:
            raise HTTPException(409,"先创建本期常规方案，再检查正式交付稿")
        revision,_,inputs=trial_context(db,key)
        saved=db.execute("SELECT payload,inputs FROM review_trials WHERE draft=?",(key,)).fetchone()
        if not saved or json.loads(saved["inputs"])!=inputs:
            raise HTTPException(409,"本期试算未完成或已过期；请先重新确认真实来源")
        trial=json.loads(saved["payload"])
        if trial.get("decision")!="orders":
            raise HTTPException(409,"先确认按订单号去重的投诉率口径")
        previous=archive["month"]
        current=archive["next_month"]
        order=next((stay.get("orders") for stay in trial.get("periods",[]) if stay["month"]==previous),None)
        prior=OrderFacts(previous,order["denominator"],order["numerator"]) if order and order.get("denominator") else None
        scopes={r["month"]:r["scope"].strip() for r in db.execute("SELECT month,scope FROM period_scopes WHERE draft=?",(key,))}
        comparable=scopes.get(previous,"")==scopes.get(current,"") and trial_fields_for(trial,previous)==trial_fields_for(trial,current)
        return profile_root/handoff["profile"],current,revision,inputs,prior,comparable,archive_facts(db,key,archive)

    def order_evidence_history(db,key):
        archive=archived_basis(db,key)
        if not archive:
            return {}
        current=archive["next_month"]
        record=db.execute("SELECT payload,inputs FROM review_trials WHERE draft=?",(key,)).fetchone()
        if not record:
            return {}
        _,_,inputs=trial_context(db,key)
        if json.loads(record["inputs"])!=inputs:
            return {}
        trial=json.loads(record["payload"])
        if trial.get("decision")!="orders":
            return {}
        confirmed={r["month"]:r["created"]
                   for r in db.execute("""SELECT p.month,r.created FROM period_reports p
                                           JOIN reviews r ON p.report=r.id WHERE p.draft=?""",(key,))}
        scopes={r["month"]:r["scope"].strip() for r in db.execute("SELECT month,scope FROM period_scopes WHERE draft=?",(key,))}
        scope=scopes.get(current,"")
        current_rules=trial_fields_for(trial,current)
        return {
            p["month"]:{**p,"retained_at":confirmed[p["month"]]}
            for p in trial.get("periods",[])
            if p["month"]<current and p["month"] in confirmed and p.get("orders") and not p.get("issues")
            and scopes.get(p["month"],"")==scope and trial_fields_for(trial,p["month"])==current_rules
        }

    def batch_origin(db,claim,name):
        links=db.execute("SELECT draft FROM review_handoffs WHERE profile=? LIMIT 2",(name,)).fetchall()
        if not links and not claim:
            return None
        if len(links)!=1 or links[0]["draft"]!=claim:
            raise HTTPException(409,"旧稿来源不属于当前常规方案，不能用于批量交付")
        return claim if archived_basis(db,claim) is not None else None

    from terminator.api.report_delivery_routes import delivery_router
    router.include_router(delivery_router(directory,connect,delivery_context,order_evidence_history,
                                           batch_gate=batch_gate,batch_origin=batch_origin,profile_root=profile_root))
    router.include_router(recognition_router(connect,state,suggestion_context))
    return router
