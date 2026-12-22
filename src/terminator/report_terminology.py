"""Private count-only receipts for terms from published chapters, not source records."""
from __future__ import annotations

import json
from contextlib import contextmanager
from contextvars import ContextVar
from pathlib import Path
from threading import Lock
from time import time

from terminator.data.revisions import atomic_write, digest, storage

_WRITES = Lock()
_MAX_ARCHIVES = 128
_RETENTION = 90 * 86400
_MAX_BYTES = 512 * 1024
_MAX_CHECKS = 200
_MAX_CANDIDATES = 512
_ACTIVE: ContextVar[dict | None] = ContextVar("chapter_term_receipts", default=None)
COUNT_KEYS = ("candidate_total", "truncated_terms", "tag_checked", "raw_checked", "skipped_terms",
              "query_errors", "no_match_terms", "checked_terms")


def public_counts(outcome, *, available=True):
    return {**{key: int(outcome.get(key, 0)) for key in COUNT_KEYS},
            "manual_review": bool(outcome.get("manual_review") or not available), "available": available}


def display_notice(outcome):
    return (f"（术语词面核对：候选 {outcome['candidate_total']}，"
            f"候选截断 {outcome['truncated_terms']}，标签命中 {outcome['tag_checked']}，"
            f"原文已查 {outcome['raw_checked']}，预算未查 {outcome['skipped_terms']}，"
            f"查询失败 {outcome['query_errors']}，无匹配 {outcome['no_match_terms']}；"
            "词面命中不代表研判成立。）")


@contextmanager
def capture():
    checks = {}
    token = _ACTIVE.set(checks)
    try:
        yield checks
    finally:
        _ACTIVE.reset(token)


def active():
    return _ACTIVE.get() is not None


def record(metric, chapter, paragraph, evidence):
    checks = _ACTIVE.get()
    if checks is None or len(checks) >= _MAX_CHECKS:
        return
    counts = evidence["audit"]
    states = evidence.get("states") or {}
    complete_basis = bool(evidence.get("source") and states and len(states) <= _MAX_CANDIDATES)
    checks[metric] = {"chapter": chapter, "paragraph": digest(paragraph), "audit": counts,
                      **({"source": evidence["source"], "scope": evidence["scope"], "start": evidence["start"],
                          "end": evidence["end"], "states": list(states.items())} if complete_basis else {})}


def _identity(path):
    from terminator.report_archive_orders import file_identity

    return file_identity(path)[1]


def _receipt_path(profile, job):
    from terminator.report_es_archive import JOB

    if not isinstance(job, str) or not JOB.fullmatch(job):
        raise ValueError("无正式作业标识")
    root = storage(Path(profile)) / "terminology-receipts"
    if root.resolve() != root:
        raise ValueError("术语回执目录不可重定向")
    return root / (job + ".json")


def save(profile, job, directory, checks, artifacts):
    if not checks:
        return
    root = Path(directory).resolve()
    try:
        files = {}
        for path in artifacts.values():
            item = Path(path).absolute()
            if item.suffix.lower() in {".md", ".markdown", ".html", ".htm", ".docx"} and item.resolve() == item:
                files[item.relative_to(root).as_posix()] = _identity(item)
        if not checks or not files:
            return
        data = json.dumps({"profile": Path(profile).name, "archive": root.name, "files": files, "checks": checks}, ensure_ascii=False,
                          separators=(",", ":")).encode()
        if len(data) <= _MAX_BYTES:
            path = _receipt_path(profile, job)
            with _WRITES:
                atomic_write(path, data)
                from terminator.report_es_archive import JOB

                known = sorted((p.stat().st_mtime, p) for p in path.parent.glob("*.json")
                               if JOB.fullmatch(p.stem) and p != path and not p.is_symlink() and p.is_file())
                for i, (stamp, name) in enumerate(known):
                    if i < len(known) - _MAX_ARCHIVES + 1 or stamp < time() - _RETENTION:
                        name.unlink(missing_ok=True)
    except (OSError, ValueError, TypeError):
        # The public report includes the contemporaneous audit regardless of
        # whether this optional, private recheck receipt could be retained.
        from terminator.logger import get_logger

        get_logger().warning("未保留本次术语补核回执，原报告不受影响")


def read(profile, job, directory, artifact):
    path = _receipt_path(profile, job)
    if path.resolve() != path:
        raise ValueError("补核回执不可重定向")
    if path.stat().st_mtime < time() - _RETENTION:
        raise FileNotFoundError("术语回执保留期届满")
    with path.open("rb") as stream:
        raw = stream.read(_MAX_BYTES + 1)
    if len(raw) > _MAX_BYTES:
        raise ValueError("术语回执范围过大")
    data = json.loads(raw)
    if (data["profile"] != Path(profile).name or data["archive"] != directory.name or data["files"].get(artifact.relative_to(directory).as_posix()) != _identity(artifact)
            or not isinstance(data["checks"], dict) or len(data["checks"]) > _MAX_CHECKS):
        raise ValueError("补核回执不是当前成品")
    return data["checks"]
