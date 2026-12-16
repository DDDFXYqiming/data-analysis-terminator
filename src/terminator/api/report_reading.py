"""Independent local review drafts. Sources are immutable and never served as active files."""

import csv
import hashlib
import json
import logging
import re
import sqlite3
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4
from zipfile import BadZipFile

from fastapi import APIRouter, Form, HTTPException, UploadFile
from pydantic import BaseModel

from terminator.report_materials import EvidenceTable, inspect_material, months
from terminator.report_reading import read_report

logger = logging.getLogger(__name__)


class ReadingSummary(BaseModel):
    id: str
    name: str
    digest: str
    created: str


class ReadingBlock(BaseModel):
    position: str
    kind: str
    original: str
    text: str
    rows: list[list[str]]
    image: str
    level: int
    note: str


class PeriodMaterial(BaseModel):
    id: str
    name: str
    month: str
    tables: list[EvidenceTable]


class PeriodReport(BaseModel):
    month: str
    key: str


class PairedReport(ReadingSummary):
    suggested_months: list[str]


class ReportReview(ReadingSummary):
    blocks: list[ReadingBlock]
    confirmed: list[int]
    materials: list[str]
    evidence: list[PeriodMaterial] = []
    periods: dict[str, PairedReport] = {}
    suggested_months: list[str] = []


def source_months(name, blocks):
    return months(name + " " + " ".join(b["text"] for b in blocks if b["level"]))


def review_router(directory: Path) -> APIRouter:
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
        return db

    @router.get("")
    def reviews() -> list[ReadingSummary]:
        with closing(connect()) as db:
            return [
                ReadingSummary(**row)
                for row in db.execute("SELECT id,name,digest,created FROM reviews ORDER BY created DESC")
            ]

    @router.get("/{key}")
    def review(key: str) -> ReportReview:
        with closing(connect()) as db:
            row = db.execute(
                "SELECT id,name,digest,created,blocks,confirmed FROM reviews WHERE id=?", (key,)
            ).fetchone()
            if not row:
                raise HTTPException(404, "核对草稿不存在")
            blocks = json.loads(row["blocks"])
            return ReportReview(
                id=key,
                name=row["name"],
                digest=row["digest"],
                created=row["created"],
                blocks=blocks,
                confirmed=json.loads(row["confirmed"]),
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

    @router.post("")
    def recognize(report: UploadFile) -> ReportReview:
        data = report.file.read(10_000_001)
        name = Path((report.filename or "").replace("\\", "/")).name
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
        draft = ReportReview(
            id=uuid4().hex,
            name=name,
            digest=hashlib.sha256(data).hexdigest(),
            created=datetime.now(timezone.utc).isoformat(),  # noqa: UP017 - Python 3.10
            blocks=blocks,
            confirmed=[],
            materials=[],
            suggested_months=source_months(name, blocks),
        )
        with closing(connect()) as db, db:
            db.execute(
                "INSERT INTO reviews VALUES (?,?,?,?,?,?,?)",
                (
                    draft.id,
                    name,
                    draft.digest,
                    draft.created,
                    data,
                    json.dumps(blocks, ensure_ascii=False),
                    "[]",
                ),
            )
        logger.info("Report review saved id=%s blocks=%d", draft.id, len(blocks))
        return draft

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
            db.execute("DELETE FROM period_reports WHERE draft=? AND report=?", (key, req.key))
            db.execute(
                "INSERT INTO period_reports VALUES (?,?,?) ON CONFLICT(draft,month) DO UPDATE SET report=excluded.report",
                (key, req.month, req.key),
            )
        return review(key)

    @router.post("/{key}/materials")
    def supplement(key: str, material: UploadFile, month: str = Form("")) -> ReportReview:
        # Parse only the selected files for evidence; never activate a dataset.
        name = Path((material.filename or "").replace(chr(92), "/")).name
        if Path(name).suffix.lower() not in (".csv", ".xlsx", ".zip", ".png", ".jpg", ".jpeg"):
            raise HTTPException(422, "请选择 CSV、XLSX、ZIP 或 PNG、JPEG 原图")
        data = material.file.read(10_000_001)
        if not data or len(data) > 10_000_000:
            raise HTTPException(422, "材料为空或超过 10 MB")
        tables = []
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
        return review(key)

    @router.delete("/{key}/materials/{digest}")
    def remove_material(key: str, digest: str) -> ReportReview:
        with closing(connect()) as db, db:
            if not db.execute(
                "DELETE FROM period_materials WHERE draft=? AND digest=?", (key, digest)
            ).rowcount:
                raise HTTPException(404, "明细附件不存在")
            db.execute("DELETE FROM materials WHERE draft=? AND digest=?", (key, digest))
        logger.info("Historical material removed draft=%s", key)
        return review(key)

    @router.put("/{key}/confirmed")
    def confirm(key: str, confirmed: list[int]) -> ReportReview:
        draft = review(key)
        if any(i < 0 or i >= len(draft.blocks) or draft.blocks[i].note for i in confirmed):
            raise HTTPException(422, "只能确认已识别的内容")
        draft.confirmed = sorted(set(confirmed))
        with closing(connect()) as db, db:
            db.execute("UPDATE reviews SET confirmed=? WHERE id=?", (json.dumps(draft.confirmed), key))
        return draft

    return router
