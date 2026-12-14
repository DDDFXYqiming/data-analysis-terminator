"""对话按会话落盘（issue #536）。

刷新页面即失忆的根因是消息只活在前端内存里。这里在 API 侧把每轮
对话追加成 JSONL（`data/chats/<conversationId>.jsonl`），提供回读，
前端刷新后按 conversationId 恢复。

设计取舍：
- 落盘在 API 进程（不是 sidecar）：转发层本来就能看到用户输入和
  done 事件的全文，sidecar 那边的 Pi 会话有 TTL，落不住。
- 只存用户消息和最终回复（含 #539/#537 的 meta）；工具步骤是过程态，
  不进回执。流中断没走到 done 的一轮不落助手行，用户行保留（有发过就有记录）。
- conversationId 必须过白名单（字母数字 . _ -），不允许路径穿越。
"""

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


def append_user(conversation_id: str, text: str) -> None:
    append_row(conversation_id, {"role": "user", "text": text})


def append_assistant(conversation_id: str, content: str, **meta) -> None:
    row = {"role": "assistant", "content": content}
    for key in ("model", "modelFallback", "requestedModel", "restarted"):
        if meta.get(key) is not None:
            row[key] = meta[key]
    append_row(conversation_id, row)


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
