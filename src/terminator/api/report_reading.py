"""Independent local review drafts. Sources are immutable and never served as active files."""

import hashlib
import json
import logging
import sqlite3
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

from fastapi import APIRouter, HTTPException, UploadFile
from pydantic import BaseModel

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


class ReportReview(ReadingSummary):
    blocks: list[ReadingBlock]
    confirmed: list[int]
    materials: list[str]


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
            return ReportReview(
                id=key,
                name=row["name"],
                digest=row["digest"],
                created=row["created"],
                blocks=json.loads(row["blocks"]),
                confirmed=json.loads(row["confirmed"]),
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

    @router.post("/{key}/materials")
    def supplement(key: str, material: UploadFile) -> ReportReview:
        # Keep as opaque evidence only. Never unpack or activate a dataset at this stage.
        name = Path((material.filename or "").replace(chr(92), "/")).name
        if Path(name).suffix.lower() not in (".csv", ".xlsx", ".zip", ".png", ".jpg", ".jpeg"):
            raise HTTPException(422, "请选择 CSV、XLSX、ZIP 或 PNG、JPEG 原图")
        data = material.file.read(10_000_001)
        if not data or len(data) > 10_000_000:
            raise HTTPException(422, "材料为空或超过 10 MB")
        with closing(connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            if not db.execute("SELECT 1 FROM reviews WHERE id=?", (key,)).fetchone():
                raise HTTPException(404, "核对草稿不存在")
            if db.execute("SELECT COUNT(*) FROM materials WHERE draft=?", (key,)).fetchone()[0] >= 10:
                raise HTTPException(422, "每份草稿最多补充 10 份材料")
            db.execute(
                "INSERT OR IGNORE INTO materials VALUES (?,?,?,?)",
                (key, name, hashlib.sha256(data).hexdigest(), data),
            )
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
