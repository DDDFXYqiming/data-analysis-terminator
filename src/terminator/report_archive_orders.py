"""Private version receipts for checked archive deliveries; no copied order rows."""
from datetime import datetime, timezone
import re

from pydantic import BaseModel

from terminator.data import dataset


class ArchiveOrderSource(BaseModel):
    dataset: str
    version: int
    snapshot: str
    size: int
    modified_ns: int
    parts: dict
    store_field: str = ""


def capture(target, parts, snapshot, field):
    from terminator.report_profile_handoff import LIVE_METRIC, RATE_METRIC

    if snapshot.owner != target.name or parts["data"].get("dataset_id") != snapshot.dataset:
        raise ValueError("正式稿与订单快照归属不同")
    stat = snapshot.path.stat()
    # Only immutable source identity, frozen filters/definitions and schema
    # types are stored here; not snapshots, row values, attachments or auth.
    data = parts["data"]
    keys = ("engine", "dataset_id", "field_types", "timezone", "date_field", "month_field", "target_month", "row_filters")
    order_parts = {
        "data": {key: data[key] for key in keys if key in data},
        "metrics": {"metrics": [
            metric for metric in parts["metrics"]["metrics"] if metric["id"] in (LIVE_METRIC, RATE_METRIC)
        ]},
    }
    return ArchiveOrderSource(dataset=snapshot.dataset, version=snapshot.version, snapshot=snapshot.path.name,
                              size=stat.st_size, modified_ns=stat.st_mtime_ns, parts=order_parts, store_field=field or "")


def matching_snapshot(target, source):
    snap = dataset.at_version(target, source.parts["data"], source.version)
    if snap.owner != target.name or (snap.dataset, snap.path.name) != (source.dataset, source.snapshot):
        raise dataset.DatasetVersionUnavailable("留存数据不能证明属于这份报告")
    try:
        stat = snap.path.stat()
    except FileNotFoundError:
        raise dataset.DatasetVersionUnavailable("此交付版本未留存可核对的订单") from None
    if (stat.st_size, stat.st_mtime_ns) != (source.size, source.modified_ns):
        raise dataset.DatasetVersionUnavailable("原订单快照已变化，不能充当交付时的版本")
    return snap


def table(db):
    db.execute("""CREATE TABLE IF NOT EXISTS archive_delivery_versions (
      job TEXT PRIMARY KEY, draft TEXT NOT NULL, basis TEXT NOT NULL, profile TEXT NOT NULL,
      month TEXT NOT NULL, created TEXT NOT NULL, files TEXT NOT NULL,
      evidence TEXT, source TEXT)""")
    db.execute("CREATE INDEX IF NOT EXISTS archive_delivery_versions_draft ON archive_delivery_versions(draft,created DESC)")


def save(db, *, job, draft, basis, profile, month, files, evidence, source, created=None):
    table(db)
    db.execute("INSERT OR IGNORE INTO archive_delivery_versions VALUES (?,?,?,?,?,?,?,?,?)",
               (job,draft,basis,profile,month,created or datetime.now(timezone.utc).isoformat(),files,evidence,source))


def load(db, draft, job, basis=None):
    if not re.fullmatch(r"[0-9a-f]{32}", job or ""):
        return None
    table(db)
    row = db.execute("SELECT * FROM archive_delivery_versions WHERE draft=? AND job=?", (draft,job)).fetchone()
    if row is None or basis is not None and row["basis"] != basis:
        return None
    return row


def previous(db, draft):
    table(db)
    return db.execute("SELECT * FROM archive_delivery_versions WHERE draft=? ORDER BY created DESC,job DESC", (draft,)).fetchall()


def save_legacy(db, key, profile, month, active):
    """Preserve the last known old artifact and its summary, without guessing rows."""
    if (not active or active["status"] != "checked" or active["files"] == "[]"
            or not re.fullmatch(r"[0-9a-f]{32}", active["job"] or "")
            or load(db,key,active["job"]) is not None):
        return
    # The old successful receipt authenticates the file identity. Any summary
    # must come from the same saved basis, never a new calculation.
    has = db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='archive_order_evidence'").fetchone()
    evidence = db.execute("SELECT evidence FROM archive_order_evidence WHERE draft=? AND basis=?",
                          (key,active["basis"])).fetchone() if has else None
    raw = evidence["evidence"] if evidence else None
    if raw:
        from terminator.report_evidence import EvidenceSnapshot
        try:
            summary=EvidenceSnapshot.model_validate_json(raw)
            if (summary.profile,summary.basis,summary.month)!=(profile,active["basis"],month):
                raw=None
        except ValueError:
            raw=None
    save(db,job=active["job"],draft=key,basis=active["basis"],profile=profile,month=month,
         files=active["files"],evidence=raw,source=None)
