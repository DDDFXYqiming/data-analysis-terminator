from __future__ import annotations

import hashlib
import sqlite3
from collections.abc import Callable
from contextlib import closing
from pathlib import Path

from fastapi import APIRouter, Header, HTTPException, Request, Response
from pydantic import BaseModel, Field


class Checkpoint(BaseModel):
    previous: str = Field(max_length=64)
    token: str = Field(pattern=r"^[a-f0-9]{32}$")
    content: str = Field(max_length=4_194_304)


def recovery_router(root: Path, database: Path, revision: Callable[[Path], str]) -> APIRouter:
    router = APIRouter(prefix="/api/editor-recovery", include_in_schema=False)

    @router.api_route("/{name}", methods=["GET", "PUT"])
    def recovery(name: str, request: Request, response: Response, checkpoint: Checkpoint | None = None,
                 x_draft_key: str = Header(pattern=r"^[a-f0-9]{64}$")) -> dict:
        target = root.resolve() / name
        if target.parent != root.resolve() or target.resolve() != target or not target.is_dir():
            raise HTTPException(404, "方案不存在")
        response.headers["Cache-Control"] = "no-store"
        owner = hashlib.sha256(x_draft_key.encode()).hexdigest()
        database.parent.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(database)) as db, db:
            db.execute("CREATE TABLE IF NOT EXISTS drafts (owner TEXT, profile TEXT, token TEXT,"
                       " content TEXT, PRIMARY KEY(owner, profile))")
            if request.method == "PUT":
                if checkpoint is None:
                    raise HTTPException(400, "缺少草稿")
                db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT token, content FROM drafts WHERE owner=? AND profile=?",
                             (owner, name)).fetchone()
            token, content = row or ("", "")
            if request.method == "PUT" and checkpoint:
                if token != checkpoint.previous and (token, content) != (checkpoint.token, checkpoint.content):
                    raise HTTPException(409, "草稿已在其他窗口更新")
                db.execute("INSERT OR REPLACE INTO drafts VALUES (?,?,?,?)",
                           (owner, name, checkpoint.token, checkpoint.content))
                return {"token": checkpoint.token}
            return {"token": token, "content": content, "revision": revision(target)}

    return router
