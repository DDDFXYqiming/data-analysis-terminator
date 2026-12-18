from __future__ import annotations

import json
import re
import threading
from datetime import datetime
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
CHAT_DIR = REPO_ROOT / "data" / "chats"

_CONV_RE = re.compile(r"^[A-Za-z0-9._-]{1,120}$")
_LOCK = threading.Lock()


class ChatHistoryError(ValueError):
    pass


def _safe_id(conversation_id: str) -> str:
    cid = (conversation_id or "").strip()
    if not _CONV_RE.match(cid):
        raise ChatHistoryError("conversationId 只能是字母/数字/. _ -（1-120 字符）")
    return cid


def _path(conversation_id: str) -> Path:
    return CHAT_DIR / f"{_safe_id(conversation_id)}.jsonl"


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def append_row(conversation_id: str, row: dict) -> None:
    """追加一行记录。row 必带 role（user/assistant）。"""
    _safe_id(conversation_id)
    if row.get("role") not in ("user", "assistant"):
        raise ChatHistoryError("row.role 必须是 user/assistant")
    row = dict(row)
    row.setdefault("at", _now())
    p = _path(conversation_id)
    p.parent.mkdir(parents=True, exist_ok=True)
    line = json.dumps(row, ensure_ascii=False)
    with _LOCK, p.open("a", encoding="utf-8") as f:
        f.write(line + "\n")


def append_user(conversation_id: str, text: str, **meta) -> None:
    row = {"role": "user", "text": text}
    for key in ("scope", "turn", "referenceLabel", "sensitive", "imageCount", "_ruleSource"):
        if meta.get(key) is not None:
            row[key] = meta[key]
    append_row(conversation_id, row)


def append_assistant(conversation_id: str, content: str, **meta) -> None:
    row = {"role": "assistant", "content": content}
    for key in ("model", "modelFallback", "requestedModel", "restarted", "trialReceipt", "scope", "turn", "thinkingLevel", "supplements", "steps", "notices", "restoredTurns", "_layoutProposals"):
        if meta.get(key) is not None:
            row[key] = meta[key]
    append_row(conversation_id, row)


def _final_notices(value: object) -> list[dict]:
    result = []
    if not isinstance(value, list):
        return result
    for item in value:
        if not isinstance(item, dict):
            continue
        kind, state = item.get("kind"), item.get("state")
        if kind == "retry" and state in ("recovered", "exhausted", "stopped"):
            attempt = item.get("attempt")
            if type(attempt) is int and attempt >= 0:
                result.append({"kind": kind, "state": state, "attempt": attempt})
        elif kind == "compact" and state in ("done", "failed", "stopped"):
            reason = item.get("reason")
            if reason in ("manual", "threshold", "overflow"):
                notice = {"kind": kind, "state": state, "reason": reason}
                if isinstance(item.get("willRetry"), bool):
                    notice["willRetry"] = item["willRetry"]
                result.append(notice)
    return result


def _restored_count(value: object) -> int | None:
    return value if type(value) is int and 1 <= value <= 32 else None


def record_reply(conversation_id: str, response: dict, *, scope: str, turn: str, trial_receipt: dict | None,
                 layout_proposals: list[dict] | None = None) -> None:
    append_assistant(
        conversation_id, str(response.get("content") or ""),
        scope=scope, turn=turn, trialReceipt=trial_receipt,
        model=response.get("model"), thinkingLevel=response.get("thinking_level"),
        modelFallback=response.get("model_fallback"), requestedModel=response.get("requested_model"),
        restarted=response.get("restarted"), notices=_final_notices(response.get("notices")),
        restoredTurns=_restored_count(response.get("restoredTurns")),
        supplements=response.get("supplements"), steps=response.get("toolSteps"),
        _layoutProposals=layout_proposals or None,
    )


def read_history(conversation_id: str) -> list[dict]:
    """按行回读；坏行跳过（半个写入不该毁掉整段历史）。"""
    p = _path(conversation_id)
    if not p.exists():
        return []
    rows: list[dict] = []
    with p.open("r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                row = json.loads(line)
            except json.JSONDecodeError:
                continue
            if isinstance(row, dict) and row.get("role") in ("user", "assistant"):
                rows.append(row)
    return rows

def layout_proposals(conversation_id: str, scope: str, wanted: set[tuple[str, str]]) -> dict:
    rows = read_history(conversation_id)
    eligible = {row["turn"] for row in rows if row.get("role") == "user"
                and row.get("scope") == scope and row.get("turn") and not row.get("sensitive")}
    result = {}
    ambiguous = set()
    for row in rows:
        if row.get("role") != "assistant" or row.get("scope") != scope or row.get("turn") not in eligible:
            continue
        proposals = row.get("_layoutProposals")
        if not isinstance(proposals, list):
            continue
        for item in proposals:
            if not isinstance(item, dict) or not all(isinstance(item.get(k), str)
                    for k in ("stepId", "sectionId", "chapterId", "title")):
                continue
            key = (row["turn"], item["stepId"])
            if key not in wanted:
                continue
            if key in result:
                ambiguous.add(key)
            result[key] = item
    return {key: value for key, value in result.items() if key not in ambiguous}


def _bounded_message(text: str, limit: int = 12_000) -> str:
    if len(text) <= limit:
        return text
    cut = "\n［这条较长，冷恢复省略了中间内容］\n"
    half = (limit - len(cut)) // 2
    return text[:half] + cut + text[-(limit - len(cut) - half):]


def completed_turns(conversation_id: str, scope: str) -> list[dict]:
    rows = read_history(conversation_id)
    users = {row["turn"]: row for row in rows if row.get("role") == "user"
             and row.get("scope") == scope and row.get("turn") and not row.get("sensitive")}
    result = []
    remaining = 48000
    for row in reversed(rows):
        if row.get("role") != "assistant" or row.get("scope") != scope:
            continue
        receipt = row.get("trialReceipt")
        if isinstance(receipt, dict) and receipt.get("status") == "attached":
            continue
        user = users.get(row.get("turn"))
        if not user or not (user.get("text") or user.get("imageCount")) or not row.get("content"):
            continue
        text = user["text"]
        if not isinstance(text, str) or not isinstance(row["content"], str):
            continue
        if user.get("imageCount"):
            text = (text + "\n" if text else "") + "［历史轮附带图片，原图不会再次发送］"
        raw_follow = row.get("supplements")
        follow = [item for item in raw_follow if isinstance(item, str)] if isinstance(raw_follow, list) else []
        if follow:
            text = "\n".join([text, *follow])
        text = _bounded_message(text)
        answer = _bounded_message(row["content"])
        remaining -= len(text) + len(answer)
        if remaining < 0 or len(result) >= 32:
            break
        result.append({"user": text, "assistant": answer})
    return result[::-1]
