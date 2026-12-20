"""Private decision receipts and render-time records; no original chat in artifacts."""
from __future__ import annotations

from contextlib import contextmanager
from contextvars import ContextVar
from hashlib import sha256
from pathlib import Path
import re
from typing import Any

_SOURCE_REVISION = re.compile(r"[a-f0-9]{16}")

_ACTIVE: ContextVar[tuple[list[dict], str] | None] = ContextVar("rule_usage", default=None)


@contextmanager
def capture(usage: list[dict], output: str):
    token = _ACTIVE.set((usage, output))
    try:
        yield
    finally:
        _ACTIVE.reset(token)


def note_use(value: dict, *, kind: str, location: str, metric: str = ""):
    capture_target = _ACTIVE.get()
    version = value.get("rule_version")
    if capture_target is None or type(version) is not int or version < 1:
        return
    usage, output = capture_target
    event = dict(version=version, kind=kind, period=str(value.get("period") or ""),
                 location=location[:160], metric=metric[:100], output=output)
    source_version = value.get("source_version")
    if kind == "shared_threshold" and type(source_version) is int and source_version > 0:
        event["sourceVersion"] = source_version
    source_revision = value.get("source_revision")
    if kind == "shared_threshold" and isinstance(source_revision, str) and _SOURCE_REVISION.fullmatch(source_revision):
        event["sourceRevision"] = source_revision
    if event not in usage:
        usage.append(event)


def trusted_actor(request) -> dict | None:
    """Only consume the ASGI principal set by deployment authentication, never a header or browser value."""
    principal = request.scope.get("user")
    if principal is None or getattr(principal, "is_authenticated", False) is not True:
        return None
    try:
        identity = principal.identity
        label = principal.display_name
    except (AttributeError, NotImplementedError):
        return None
    if not isinstance(identity, str) or not identity.strip() or len(identity) > 200:
        return None
    return {"id": identity, "label": label[:120] if isinstance(label, str) and label.strip() else "已认证（无显示名）"}


def public_decision(row, evidence: dict | None, *, viewer: str) -> dict:
    shared = row.profile != viewer
    original = (evidence or {}) if not shared else {}
    actor = original.get("actor")
    reference = original.get("source")
    source_state = ("shared" if shared else "not_recorded" if not isinstance(reference, dict)
                    else "restricted" if reference.get("actor") else "unverified")
    return {
        "version": row.version, "purpose": row.purpose, "target": row.target.model_dump(),
        "threshold": row.threshold, "ordersAbove": row.orders_above,
        "terminology": row.terminology.model_dump() if row.terminology else None,
        "scope": row.scope, "period": row.period, "operation": row.operation,
        "enabled": row.enabled, "restoredFrom": row.restored_from, "confirmedAt": None if shared else row.created,
        "scopeLabel": "当前已获准方案" if shared else "本方案",
        "shared": shared,
        "confirmationId": original.get("receipt"),
        "confirmedBy": actor.get("label") if isinstance(actor, dict) else None,
        "reason": original.get("reason") or "",
        "confirmPeriod": original.get("period") or "",
        "sourceState": source_state,
    }


def manifest_usage(manifest) -> list[dict[str, Any]] | None:
    if not isinstance(manifest, dict) or manifest.get("mock") is not False:
        return None
    entries = manifest.get("business_rule_usage")
    if not isinstance(entries, list):
        return None
    return [{**{key: item[key] for key in ("version", "kind", "period", "location", "metric", "output")},
             **({"sourceVersion": item["sourceVersion"]} if item.get("kind") == "shared_threshold"
                and type(item.get("sourceVersion")) is int and item["sourceVersion"] > 0 else {}),
             **({"sourceRevision": item["sourceRevision"]} if item.get("kind") == "shared_threshold"
                and isinstance(item.get("sourceRevision"), str) and _SOURCE_REVISION.fullmatch(item["sourceRevision"])
                else {})}
            for item in entries if isinstance(item, dict)
            and type(item.get("version")) is int and item["version"] > 0
            and item.get("output") in {"markdown", "html", "docx", "ledger", "narrative"}
            and item.get("kind") in {"ranking", "sample", "terminology", "shared_threshold"}
            and all(isinstance(item.get(key), str) for key in ("period", "location", "metric"))]


def recorded_usage_for(directory: Path) -> list[dict[str, Any]] | None:
    from terminator.report_history import read_manifest

    if (directory / "manifest.json").is_symlink():
        return None
    return manifest_usage(read_manifest(directory))


def used_reports(outputs: Path, profile: str, version: int) -> list[dict[str, Any]]:
    from terminator.report_history import read_manifest

    if not outputs.is_dir():
        return []
    result = []
    for directory in sorted(outputs.iterdir(), reverse=True):
        if not directory.name.startswith("report_") or directory.is_symlink() or not directory.is_dir():
            continue
        if (directory / "manifest.json").is_symlink():
            continue
        manifest = read_manifest(directory)
        if not manifest or manifest.get("profile") != profile or manifest.get("mock") is not False:
            continue
        files = manifest.get("files")
        if not isinstance(files, dict):
            continue
        selected = [e for e in (manifest_usage(manifest) or []) if e["version"] == version]
        if not selected:
            continue
        applicable = {e["output"] for e in selected}
        file_links = []
        for rel in files.values():
            if not isinstance(rel, str) or not rel or rel.split("/", 1)[0] not in applicable:
                continue
            f = directory / rel
            if f.is_file() and f.resolve().is_relative_to(directory.resolve()):
                file_links.append({"rel": rel, "name": f.name})
        result.append({
            "name": directory.name, "title": str(manifest.get("title") or ""),
            "generatedAt": str(manifest.get("generated_at") or ""), "uses": selected, "files": file_links,
        })
        if len(result) >= 25:
            break
    return result


_MARKER = re.compile(r"[a-f0-9]{32}")


def chat_marker(value, request, *, eligible: bool) -> dict | None:
    if not eligible or not isinstance(value, str) or not _MARKER.fullmatch(value):
        return None
    actor = trusted_actor(request)
    return {"marker": sha256(value.encode()).hexdigest(), "actor": actor["id"] if actor else None}


def _safe_original(row, profile):
    return (row.get("role") == "user" and row.get("scope") == profile
            and not row.get("sensitive") and not row.get("imageCount")
            and isinstance(row.get("text"), str) and 0 < len(row["text"]) <= 180)


def bind_source(profile: str, conversation: str, marker: str, actor: dict | None) -> dict | None:
    """Correlate an actual server-recorded turn. The marker does not grant read access."""
    from terminator.chat_history import ChatHistoryError, read_history

    try:
        rows = read_history(conversation)
    except (ChatHistoryError, OSError, UnicodeError):
        return None
    expected = sha256(marker.encode()).hexdigest()
    seen = []
    for row in rows:
        source = row.get("_ruleSource")
        if _safe_original(row, profile) and isinstance(source, dict) and source.get("marker") == expected:
            seen.append(row)
    if len(seen) != 1 or not isinstance(seen[0].get("turn"), str):
        return None
    row = seen[0]
    if row["_ruleSource"].get("actor") != (actor or {}).get("id"):
        return None
    return {"conversation": conversation, "profile": profile, "turn": row["turn"],
            "digest": sha256(row["text"].encode()).hexdigest(), "actor": row["_ruleSource"].get("actor")}


def original_source(reference, actor, *, read=None) -> dict:
    from terminator.chat_history import ChatHistoryError, read_history

    if not isinstance(reference, dict):
        return {"status": "not_recorded"}
    if not actor or not reference.get("actor") or reference["actor"] != actor["id"]:
        return {"status": "restricted"}
    try:
        rows = (read or read_history)(reference["conversation"])
    except (ChatHistoryError, OSError, UnicodeError):
        return {"status": "unavailable"}
    matches = [row for row in rows if row.get("role") == "user" and row.get("scope") == reference["profile"]
               and row.get("turn") == reference["turn"]]
    if len(matches) != 1 or not _safe_original(matches[0], reference["profile"]):
        return {"status": "unavailable"}
    row = matches[0]
    original = row.get("_ruleSource")
    if (not isinstance(original, dict) or original.get("actor") != actor["id"]
            or sha256(row["text"].encode()).hexdigest() != reference["digest"]):
        return {"status": "unavailable"}
    return {"status": "available", "text": row["text"], "at": row.get("at")}
