"""The one latest attempt for each review draft, separate from its committed trial."""
from contextlib import closing
import logging
import time
from typing import Literal
from uuid import uuid4

from fastapi import HTTPException
from pydantic import BaseModel

logger = logging.getLogger(__name__)
LEASE_SECONDS = 300
MAX_PARALLEL_TRIALS = 2


class DraftTrialRun(BaseModel):
    id: str = ""
    status: Literal["idle", "running", "complete", "cancelled", "failed", "interrupted"] = "idle"
    stage: Literal["准备输入", "读取明细", "复用当期已核材料", "核对并提交"] = "准备输入"
    month: str = ""
    rows: int = 0
    error: str = ""


class TrialAbandoned(Exception):
    """Cancellation, expiry, or a newer attempt took precedence."""


def trial_run_table(db):
    db.execute("""CREATE TABLE IF NOT EXISTS review_trial_runs (
        draft TEXT PRIMARY KEY, id TEXT NOT NULL, status TEXT NOT NULL, stage TEXT NOT NULL,
        month TEXT NOT NULL, rows INTEGER NOT NULL, error TEXT NOT NULL, deadline REAL NOT NULL,
        request_hash TEXT NOT NULL)""")


def read_run(db, draft: str) -> DraftTrialRun:
    row = db.execute("SELECT * FROM review_trial_runs WHERE draft=?", (draft,)).fetchone()
    if not row:
        return DraftTrialRun()
    data = dict(row)
    if data["status"] == "running" and time.time() >= data["deadline"]:
        data["status"] = "interrupted"
        data["error"] = "试算没有完成，未写入本期结果；可沿用附件重新读取。"
    return DraftTrialRun.model_validate(data)


def start_run(db, draft: str, request_hash: str) -> tuple[DraftTrialRun, bool]:
    current = read_run(db, draft)
    if current.status == "running":
        saved = db.execute("SELECT request_hash FROM review_trial_runs WHERE draft=?", (draft,)).fetchone()
        if saved["request_hash"] != request_hash:
            raise HTTPException(409, "当前草稿正在试算另一组字段，请等待或取消后再试")
        return current, False
    now = time.time()
    if db.execute("SELECT COUNT(*) FROM review_trial_runs WHERE status='running' AND deadline>?",
                  (now,)).fetchone()[0] >= MAX_PARALLEL_TRIALS:
        raise HTTPException(409, "已有两份试算在运行，请等待或取消后重试")
    result = DraftTrialRun(id=uuid4().hex, status="running")
    db.execute("""INSERT INTO review_trial_runs VALUES (?,?,'running',?,'',0,'',?,?)
        ON CONFLICT(draft) DO UPDATE SET id=excluded.id,status='running',stage=excluded.stage,
        month='',rows=0,error='',deadline=excluded.deadline,request_hash=excluded.request_hash""",
        (draft, result.id, result.stage, now+LEASE_SECONDS, request_hash))
    return result, True


def cancel_run(db, draft: str, token: str) -> DraftTrialRun:
    current = read_run(db, draft)
    if current.id != token:
        raise HTTPException(409, "这次试算已被更新，请读取当前状态")
    if current.status == "running":
        db.execute("UPDATE review_trial_runs SET status='cancelled' WHERE draft=? AND id=?", (draft,token))
    return read_run(db, draft)


class TrialRunControl:
    def __init__(self, connect, draft: str, token: str):
        self.connect, self.draft, self.token = connect, draft, token
        self.last_ping = 0.0

    def progress(self, stage: str, month: str, rows: int, *, force: bool = False):
        now = time.monotonic()
        if not force and now-self.last_ping < .2:
            return
        with closing(self.connect()) as db, db:
            alive = db.execute("""UPDATE review_trial_runs SET stage=?,month=?,rows=?
                WHERE draft=? AND id=? AND status='running' AND deadline>?""",
                (stage,month,rows,self.draft,self.token,time.time())).rowcount
            if not alive:
                raise TrialAbandoned
        self.last_ping = now

    def finish(self, db):
        """Must be committed in the same write transaction as the trial result."""
        if not db.execute("""UPDATE review_trial_runs SET status='complete'
                WHERE draft=? AND id=? AND status='running' AND deadline>?""",
                (self.draft,self.token,time.time())).rowcount:
            raise TrialAbandoned

    def fail(self, detail: str):
        with closing(self.connect()) as db, db:
            failed = db.execute("""UPDATE review_trial_runs SET status='failed',error=?
                WHERE draft=? AND id=? AND status='running' AND deadline>?""",
                (detail[:460],self.draft,self.token,time.time())).rowcount
        if failed:
            logger.info("Historical trial failed draft=%s run=%s", self.draft,self.token)
