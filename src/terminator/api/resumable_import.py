from __future__ import annotations

import hashlib
import json
import os
import re
import secrets
import shutil
import sqlite3
import time
from collections.abc import Callable
from contextlib import closing, contextmanager
from pathlib import Path
from typing import Annotated

from fastapi import APIRouter, Header, HTTPException, Request, UploadFile
from pydantic import BaseModel, ConfigDict, Field
from starlette.concurrency import run_in_threadpool

from terminator.api.file_check import SUPPORTED_FORMATS
from terminator.api.import_archive import UPLOAD_MIB

MIB = 1024**2
TABLE_MIB = 100
CHUNK = 4 * MIB
TTL = 24 * 3600
MAX_SESSIONS = 8
MAX_BYTES = 1024 * MIB
MIN_FREE = 256 * MIB
SHA = r"^[a-f0-9]{64}$"
TOKEN = r"^[a-f0-9]{48}$"
PartDigest = Annotated[str, Field(pattern=SHA)]
UploadHeader = Annotated[str | None, Header(alias="X-DAT-Upload", pattern=TOKEN)]


class UploadManifest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    filename: str = Field(min_length=1, max_length=512)
    size: int = Field(gt=0, le=UPLOAD_MIB * MIB)
    parts: list[PartDigest] = Field(min_length=1, max_length=UPLOAD_MIB * MIB // CHUNK)


class UploadStatus(BaseModel):
    token: str
    received: int
    chunkBytes: int
    complete: bool
    expiresAt: float


class UploadReady(BaseModel):
    sha256: str


def _expired() -> HTTPException:
    return HTTPException(410, "这份上传已过期或不属于当前方案，请重新选择文件")


class ImportUploads:
    """Private, bounded staging only. Import still requires the ordinary review receipt."""

    def __init__(self, root: Path):
        self.root = root

    def _path(self, token: str) -> Path:
        if not re.fullmatch(TOKEN, token):
            raise _expired()
        return self.root / (token + ".part")

    @contextmanager
    def _transaction(self):
        try:
            self.root.mkdir(mode=0o700, parents=True, exist_ok=True)
            with closing(sqlite3.connect(self.root / "index.sqlite3", timeout=10)) as db, db:
                db.row_factory = sqlite3.Row
                db.execute("BEGIN IMMEDIATE")
                db.execute("""
                    CREATE TABLE IF NOT EXISTS uploads (
                        token TEXT PRIMARY KEY, profile TEXT NOT NULL, filename TEXT NOT NULL,
                        size INTEGER NOT NULL, parts TEXT NOT NULL, received INTEGER NOT NULL DEFAULT 0,
                        expires REAL NOT NULL, digest TEXT
                    )
                """)
                yield db
        except (OSError, sqlite3.Error) as exc:
            raise HTTPException(503, "暂存文件失败，请检查服务端的可用空间后重试") from exc

    def _clean(self, db) -> None:
        for (token,) in db.execute("SELECT token FROM uploads WHERE expires<=?", (time.time(),)).fetchall():
            try:
                self._path(token).unlink(missing_ok=True)
            except OSError:
                continue  # Windows may still have the file open; retry on the next operation.
            db.execute("DELETE FROM uploads WHERE token=?", (token,))

    def _find(self, db, profile: str, token: str):
        self._path(token)
        row = db.execute("SELECT * FROM uploads WHERE token=? AND profile=?", (token, profile)).fetchone()
        if not row or row["expires"] <= time.time():
            raise _expired()
        return row

    def _touch(self, db, token: str) -> float:
        expires = time.time() + TTL
        db.execute("UPDATE uploads SET expires=? WHERE token=?", (expires, token))
        return expires

    def _status(self, row, expires: float, *, received: int | None = None) -> dict:
        return {"token": row["token"], "received": row["received"] if received is None else received,
                "chunkBytes": CHUNK, "complete": row["digest"] is not None, "expiresAt": expires}

    def begin(self, profile: str, manifest: UploadManifest, token: str | None) -> dict:
        name = manifest.filename.strip()
        if not name or re.search(r"[/\\\x00-\x1f]", name) or not name.lower().endswith(SUPPORTED_FORMATS):
            raise HTTPException(400, "请选择有效的 Excel、UTF-8 CSV 或 ZIP 文件名")
        limit = UPLOAD_MIB if name.lower().endswith(".zip") else TABLE_MIB
        if manifest.size > limit * MIB or len(manifest.parts) != (manifest.size + CHUNK - 1) // CHUNK:
            raise HTTPException(400, f"文件超过 {limit} MiB，或者分片清单与文件大小不一致")
        parts = json.dumps(manifest.parts, separators=(",", ":"))
        with self._transaction() as db:
            self._clean(db)
            if token:
                previous = self._find(db, profile, token)
                if (previous["filename"], previous["size"], previous["parts"]) != (name, manifest.size, parts):
                    raise HTTPException(409, "所选文件内容与暂存记录不一致")
                return self._status(previous, self._touch(db, token))
            count, reserved = db.execute("SELECT count(*), coalesce(sum(size), 0) FROM uploads").fetchone()
            if count >= MAX_SESSIONS or reserved + manifest.size > MAX_BYTES:
                raise HTTPException(429, "暂存空间已满，请先完成已选文件的导入，或等待未完成的暂存过期")
            token = secrets.token_hex(24)
            expires = time.time() + TTL
            db.execute(
                "INSERT INTO uploads(token,profile,filename,size,parts,expires) VALUES(?,?,?,?,?,?)",
                (token, profile, name, manifest.size, parts, expires),
            )
            return self._status(self._find(db, profile, token), expires)

    def put(self, profile: str, token: str, index: int, data: bytearray) -> dict:
        with self._transaction() as db:
            row = self._find(db, profile, token)
            parts = json.loads(row["parts"])
            if index < 0 or index >= len(parts) or index > row["received"]:
                raise HTTPException(409, "上传进度已变化，请重新核对缺少的分片")
            offset = index * CHUNK
            if len(data) != min(CHUNK, row["size"] - offset) or hashlib.sha256(data).hexdigest() != parts[index]:
                raise HTTPException(400, "分片长度或内容校验失败，请重新选择原文件")
            if index < row["received"]:
                return self._status(row, self._touch(db, token))
            if shutil.disk_usage(self.root).free < MIN_FREE + len(data):
                raise HTTPException(503, "服务端磁盘空间不足，已保留先前收到的分片")
            path = self._path(token)
            # Roll back bytes left by an unacknowledged request or process restart.
            with path.open("r+b" if path.exists() else "xb") as assembled:
                if assembled.seek(0, os.SEEK_END) < offset:
                    raise HTTPException(409, "暂存文件已损坏，请重新上传")
                assembled.truncate(offset)
                assembled.seek(offset)
                assembled.write(data)
                assembled.flush()
                os.fsync(assembled.fileno())
            db.execute("UPDATE uploads SET received=? WHERE token=?", (index + 1, token))
            return self._status(row, self._touch(db, token), received=index + 1)

    def complete(self, profile: str, token: str) -> dict:
        with self._transaction() as db:
            row = self._find(db, profile, token)
            if row["digest"]:
                self._touch(db, token)
                return {"sha256": row["digest"]}
            parts = json.loads(row["parts"])
            if row["received"] != len(parts):
                raise HTTPException(409, "仍有分片未上传")
            whole = hashlib.sha256()
            with self._path(token).open("rb") as staged:
                for index, digest in enumerate(parts):
                    block = staged.read(CHUNK)
                    if len(block) != min(CHUNK, row["size"] - index * CHUNK) or hashlib.sha256(block).hexdigest() != digest:
                        raise HTTPException(409, "暂存文件未通过完整校验，请重新上传")
                    whole.update(block)
                if staged.read(1):
                    raise HTTPException(409, "暂存文件大小已变化，请重新上传")
            db.execute("UPDATE uploads SET digest=? WHERE token=?", (whole.hexdigest(), token))
            self._touch(db, token)
            return {"sha256": whole.hexdigest()}

    def verify(self, profile: str, token: str, filename: str, digest: str) -> None:
        with self._transaction() as db:
            row = self._find(db, profile, token)
            if not row["digest"] or row["filename"] != filename or row["digest"] != digest:
                raise HTTPException(409, "待导入文件与已校验的上传不一致，请重新审阅")

    @contextmanager
    def open(self, profile: str, token: str, *, filename: str | None = None, digest: str | None = None):
        with self._transaction() as db:
            row = self._find(db, profile, token)
            if not row["digest"] or (filename is not None and (filename, digest) != (row["filename"], row["digest"])):
                raise HTTPException(409, "文件尚未完成校验，或与确认时的文件不一致")
            self._touch(db, token)
            staged = self._path(token).open("rb")
            if os.fstat(staged.fileno()).st_size != row["size"]:
                staged.close()
                raise HTTPException(409, "暂存文件大小已变化，请重新上传")
        with staged:
            yield UploadFile(staged, filename=row["filename"], size=row["size"]), row["digest"]

    def discard(self, profile: str, token: str) -> None:
        with self._transaction() as db:
            self._find(db, profile, token)
            self._path(token).unlink(missing_ok=True)
            db.execute("DELETE FROM uploads WHERE token=?", (token,))


def upload_router(store: ImportUploads, authorize: Callable[[str], None], headers) -> APIRouter:
    import asyncio

    router = APIRouter(prefix="/api/profiles/{name}/import/uploads")
    incoming = asyncio.Semaphore(2)  # Limit concurrent raw chunk bodies in memory.

    def required(token: str | None) -> str:
        if token is None:
            raise _expired()
        return token

    @router.post("", response_model=UploadStatus)
    def begin(name: str, body: UploadManifest, upload: UploadHeader = None):
        authorize(name)
        return store.begin(name, body, upload)

    @router.put("/parts/{part}", response_model=UploadStatus)
    async def put(name: str, part: int, request: Request, upload: UploadHeader = None):
        token = required(upload)
        await run_in_threadpool(authorize, name)
        length = request.headers.get("content-length")
        if length is not None and (not length.isdecimal() or len(length) > 8 or int(length) > CHUNK):
            raise HTTPException(413, "分片超过 4 MiB")
        async with incoming:
            data = bytearray()
            async for packet in request.stream():
                if len(data) + len(packet) > CHUNK:
                    raise HTTPException(413, "分片超过 4 MiB")
                data.extend(packet)
            return await run_in_threadpool(store.put, name, token, part, data)

    @router.post("/complete", response_model=UploadReady)
    def complete(name: str, upload: UploadHeader = None):
        authorize(name)
        return store.complete(name, required(upload))

    @router.post("/headers")
    def staged_headers(name: str, upload: UploadHeader = None):
        authorize(name)
        with store.open(name, required(upload)) as (staged, digest):
            return headers(name, staged, digest=digest)

    @router.delete("")
    def discard(name: str, upload: UploadHeader = None):
        authorize(name)
        store.discard(name, required(upload))
        return {"ok": True}

    return router
