"""Associate completed chat proposals with an actual confirmed write, never replay them."""
from __future__ import annotations

import re
import secrets
from datetime import datetime, timezone

from terminator import chat_history

RESULT_KEY = "_chatSavedLayout"
LIMIT = 12
STEP = re.compile(r"[A-Za-z0-9_.:-]{1,120}")


def section_proposal(event: object) -> dict | None:
    """A relay-side descriptor; only FastAPI gives this edit a permanent identity."""
    if not isinstance(event, dict) or event.get("kind") != "addSection":
        return None
    step, parent, title = (event.get(k) for k in ("stepId", "chapterId", "title"))
    if not isinstance(step, str) or not STEP.fullmatch(step):
        return None
    if not isinstance(parent, str) or not parent or len(parent) > 120:
        return None
    if not isinstance(title, str) or not title.strip() or len(title) > 160:
        return None
    return {"stepId": step, "chapterId": parent, "title": title.strip(),
            "sectionId": "ai_section_" + secrets.token_hex(16)}


def _chapters(report: dict) -> list:
    value = report.get("chapters")
    return [ch for ch in value if isinstance(ch, dict)] if isinstance(value, list) else []


def _sections(ch: dict) -> list:
    value = ch.get("sections")
    return [s for s in value if isinstance(s, dict)] if isinstance(value, list) else []


def _matching(report: dict, section: str) -> list:
    return [(ch, s) for ch in _chapters(report) for s in _sections(ch) if s.get("id") == section]


def _status(report: dict, item: dict) -> str:
    matches = _matching(report, item["sectionId"])
    if not matches:
        return "removed"
    if len(matches) != 1:
        return "ambiguous"
    chapter, section = matches[0]
    if str(chapter.get("id")) != item["chapterId"]:
        return "moved"
    if sum(str(ch.get("id")) == item["chapterId"] for ch in _chapters(report)) != 1:
        return "ambiguous"
    title = section.get("title", "")
    return "current" if title == item["title"] else "renamed"


def verified_write(profile: str, anchor, before: dict, submitted: dict, after: dict) -> dict | None:
    """The JSONL holds trusted candidates; the confirm body's layout must be the write."""
    wanted = {(ref.turnId, ref.stepId) for ref in anchor.changes}
    candidates = chat_history.layout_proposals(anchor.conversationId, profile, wanted)
    records = []
    at = datetime.now(timezone.utc).isoformat(timespec="seconds")
    for (turn, step), one in candidates.items():
        sid = one["sectionId"]
        if _matching(before, sid):
            continue
        if _status(submitted, one) == _status(after, one) == "current":
            records.append({**one, "turnId": turn, "savedAt": at})
    return {"conversationId": anchor.conversationId, "records": records} if records else None


def current_records(records: list[dict], report: dict) -> list[dict]:
    seen = set()
    result = []
    for one in records:
        if one["sectionId"] in seen:
            continue
        seen.add(one["sectionId"])
        status = _status(report, one)
        visible = {"title": one["title"], "savedAt": one["savedAt"], "status": status}
        if status == "current":
            # Location is derived from the same formal tree, not by matching a name.
            chapters = _chapters(report)
            chapter, section = _matching(report, one["sectionId"])[0]
            visible.update(chapter=str(chapter.get("title") or "")[:160],
                           chapterPosition=next(i for i, value in enumerate(chapters, 1) if value is chapter),
                           sectionPosition=next(i for i, value in enumerate(_sections(chapter), 1) if value is section))
        result.append(visible)
        if len(result) == LIMIT:
            break
    return result
