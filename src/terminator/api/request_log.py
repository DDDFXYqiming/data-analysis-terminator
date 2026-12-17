from __future__ import annotations

import asyncio
import json
import logging
import re
import secrets
import time
from typing import Any

from starlette.datastructures import MutableHeaders
from starlette.types import ASGIApp, Message, Receive, Scope, Send

log = logging.getLogger("terminator.api")

REQUEST_ID_HEADER = "X-Request-ID"
TURN_ID_HEADER = "X-DAT-Turn-ID"
_SAFE_TOKEN = re.compile(r"[^A-Za-z0-9_.:/-]+")

_TOOL_CATEGORIES = {
    "request_operation": "operation",
    "list_metrics": "read",
    "get_metric_definition": "read",
    "list_modules": "read",
    "get_report_structure": "read",
    "list_reports": "read",
    "list_report_files": "read",
    "rename_section": "proposal",
    "add_chapter": "proposal",
    "add_section": "proposal",
    "delete_chapter": "proposal",
    "delete_section": "proposal",
    "add_block": "proposal",
    "move_section": "proposal",
    "move_block": "proposal",
    "duplicate_block": "proposal",
    "update_block": "proposal",
    "set_block_title_short": "proposal",
    "set_metric_short": "proposal",
    "set_table_columns_short": "proposal",
    "add_ledger_sheet": "proposal",
    "select_ledger_columns": "proposal",
    "propose_ledger": "proposal",
    "check_metric_plan": "read",
    "extend_profile_plan": "proposal",
    "preview_profile_plan": "read",
}
outcomes = {"ok", "validation_rejected", "validation_failed", "needs_profile", "failed", "error"}


def safe_token(value: object, fallback: str = "unknown", limit: int = 120) -> str:
    if not isinstance(value, (str, int, float)):
        return fallback
    cleaned = _SAFE_TOKEN.sub("_", str(value).strip())[:limit].strip("_")
    return cleaned or fallback


def _model_field(value: object) -> str:
    return safe_token(value, "-", 160) if value else "-"


def _route(scope: Scope) -> str:
    route = scope.get("route")
    template = getattr(route, "path", None)
    if isinstance(template, str) and template.startswith("/"):
        return template
    return "unmatched"


class RequestTrace:
    def __init__(self, scope: Scope):
        self.scope = scope
        self.method = str(scope.get("method") or "?")
        self.request_id = secrets.token_hex(16)
        self.started = time.perf_counter()
        self.response_started: float | None = None
        self.first_event: float | None = None
        self.status = 0
        self.content_type = ""
        self.response_complete = False
        self.transport = "pending"
        self.business = "not_applicable"
        self.error_stage = "none"
        self.error_code = "none"
        self.retries = 0
        self.kind = "http"
        self.turn_id = ""
        self.mode = "-"
        self.selection = "-"
        self.trial_reference = "-"
        self.requested_model = "-"
        self.thinking = "-"
        self.actual_model = "-"
        self.restarted = "-"
        self.proposals = 0
        self.tools = 0
        self.tool_failures = 0
        self._offset = self.started
        self._partial = bytearray()
        self._tool_started: dict[str, float] = {}

    def header(self) -> float | None:
        if self.response_started is None:
            return None
        return (self.response_started - self.started) * 1000

    def first_event_ms(self) -> float | None:
        if self.first_event is None:
            return None
        return (self.first_event - self.started) * 1000

    def begin_chat(self, *, mode: str, selection: str, trial: str,
                   requested_model: object, thinking: object, streaming: bool) -> str:
        self.kind = "chat_stream" if streaming else "chat"
        self.turn_id = secrets.token_hex(16)
        self.mode = safe_token(mode, "unknown", 32)
        self.selection = safe_token(selection, "none", 48)
        self.trial_reference = safe_token(trial, "none", 48)
        self.requested_model = _model_field(requested_model)
        self.thinking = _model_field(thinking)
        if streaming:
            self.business = "pending"
        return self.turn_id

    def add_retry(self) -> None:
        self.retries += 1

    def mark_business_error(self, stage: str, code: str) -> None:
        self.business = "error"
        if self.error_stage == "none":
            self.error_stage = safe_token(stage, "unknown", 48)
        if self.error_code == "none":
            self.error_code = safe_token(code, "unknown", 64)

    def mark_cancelled(self, code: str = "client_disconnect") -> None:
        if self.business != "success":
            self.business = "cancelled"
            if self.error_stage == "none":
                self.error_stage = "stream"
            if self.error_code == "none":
                self.error_code = safe_token(code, "client_disconnect", 64)

    def complete_chat_response(self, data: dict[str, Any]) -> None:
        self.actual_model = _model_field(data.get("model"))
        self.thinking = _model_field(data.get("thinking_level") or self.thinking)
        restarted = data.get("restarted")
        self.restarted = "true" if restarted else "false"
        if self.business not in ("error", "cancelled"):
            self.business = "success"

    def on_response_start(self, message: Message) -> None:
        self.response_started = time.perf_counter()
        self.status = int(message.get("status") or 0)
        headers = MutableHeaders(scope=message)
        headers[REQUEST_ID_HEADER] = self.request_id
        if self.turn_id:
            headers[TURN_ID_HEADER] = self.turn_id
        self.content_type = (headers.get("content-type") or "").split(";", 1)[0].strip().lower()

    def on_body(self, body: bytes, more_body: bool) -> None:
        if self.kind == "chat_stream" and body:
            self._partial.extend(body)
            while True:
                at = self._partial.find(b"\n")
                if at < 0:
                    break
                line = bytes(self._partial[:at]).strip()
                del self._partial[:at + 1]
                if line:
                    self.observe_line(line)
        if not more_body:
            if self.kind == "chat_stream" and self._partial.strip():
                self.observe_line(bytes(self._partial).strip())
                self._partial.clear()
            self.response_complete = True
            self.transport = "complete"

    def observe_line(self, line: bytes) -> None:
        try:
            event = json.loads(line)
        except (UnicodeDecodeError, ValueError, TypeError):
            return
        if not isinstance(event, dict):
            return
        if self.first_event is None:
            self.first_event = time.perf_counter()
        if self.kind != "chat_stream":
            return
        tool = event.get("tool")
        state = event.get("stepState")
        if isinstance(tool, str):
            name = safe_token(tool, "unknown", 64)
            call_id = safe_token(event.get("stepId"), "unknown", 100)
            if state == "running":
                self._tool_started.setdefault(call_id, time.perf_counter())
            elif state in ("done", "failed"):
                started = self._tool_started.pop(call_id, None)
                reported = event.get("stepMs")
                duration = float(reported) if isinstance(reported, (int, float)) and reported >= 0 else (
                    (time.perf_counter() - started) * 1000 if started is not None else -1.0
                )
                outcome = safe_token(event.get("stepOutcome"), "ok" if state == "done" else "failed", 48)
                if outcome not in outcomes:
                    outcome = "failed"
                self.tools += 1
                if outcome != "ok":
                    self.tool_failures += 1
                log.info(
                    "chat_tool request_id=%s turn_id=%s call_id=%s tool=%s category=%s outcome=%s duration_ms=%.0f",
                    self.request_id, self.turn_id, call_id, name, _TOOL_CATEGORIES.get(name, "other"), outcome, duration,
                )
        notice = event.get("notice")
        if isinstance(notice, dict) and notice.get("kind") == "retry" and notice.get("state") == "waiting":
            self.retries += 1
        op = event.get("draftOp")
        if isinstance(op, dict):
            self.proposals += 1
            log.info(
                "chat_proposal request_id=%s turn_id=%s step_id=%s kind=%s",
                self.request_id, self.turn_id, safe_token(op.get("stepId"), "-", 100),
                safe_token(op.get("kind"), "unknown", 48),
            )
        error = event.get("error")
        if isinstance(error, str) and error.strip():
            stage = self.error_stage if self.error_stage != "none" else "stream"
            code = event.get("errorCode")
            code = safe_token(code, "stream_error", 64) if code else "stream_error"
            self.mark_business_error(stage, code)
        if event.get("done") is True:
            if self.business not in ("error", "cancelled"):
                self.business = "success"
            self.actual_model = _model_field(event.get("model"))
            if event.get("thinking_level"):
                self.thinking = _model_field(event.get("thinking_level"))
            self.restarted = "true" if event.get("restarted") else "false"

    def finish(self) -> None:
        if self.status >= 400 and self.kind in ("http", "chat", "chat_stream"):
            if self.kind in ("chat", "chat_stream"):
                self.business = "error"
            self.error_stage = "http"
            self.error_code = f"http_{self.status}"
        elif self.kind == "chat_stream" and self.business == "pending":
            if self.response_complete:
                self.business = "error"
                self.error_stage = "stream"
                self.error_code = "missing_done"
            else:
                self.business = "cancelled"
                self.error_stage = "transport" if self.error_stage == "none" else self.error_stage
                self.error_code = "client_disconnect" if self.error_code == "none" else self.error_code
        if self.response_complete:
            self.transport = "complete"
        elif self.transport == "pending":
            self.transport = "aborted"
        if not self.response_complete and self.error_stage == "none":
            self.error_stage = "transport"
            self.error_code = "connection_closed"
        duration = (time.perf_counter() - self.started) * 1000
        ttfb = self.header()
        first = self.first_event_ms()
        fields = {
            "id": self.request_id,
            "method": self.method,
            "route": _route(self.scope),
            "status": self.status or 500,
            "transport": self.transport,
            "business": self.business,
            "duration_ms": f"{duration:.0f}",
            "ttfb_ms": "-" if ttfb is None else f"{ttfb:.0f}",
            "first_event_ms": "-" if first is None else f"{first:.0f}",
            "retries": self.retries,
            "error_stage": self.error_stage,
            "error_code": self.error_code,
            "turn_id": self.turn_id or "-",
            "mode": self.mode,
            "selection": self.selection,
            "trial_reference": self.trial_reference,
            "requested_model": self.requested_model,
            "model": self.actual_model,
            "thinking": self.thinking,
            "restarted": self.restarted,
            "proposals": self.proposals,
            "tools": self.tools,
            "tool_failures": self.tool_failures,
        }
        line = " ".join(f"{key}={value}" for key, value in fields.items())
        failed = (
            (self.status or 500) >= 400 or self.transport != "complete" or
            self.business in ("error", "cancelled", "incomplete")
        )
        (log.warning if failed else log.info)("request %s", line)


class RequestLogMiddleware:
    def __init__(self, app: ASGIApp):
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        trace = RequestTrace(scope)
        scope.setdefault("state", {})["request_trace"] = trace

        async def wrapped_send(message: Message) -> None:
            if message["type"] == "http.response.start":
                trace.on_response_start(message)
            elif message["type"] == "http.response.body":
                trace.on_body(message.get("body", b""), bool(message.get("more_body", False)))
            await send(message)

        try:
            await self.app(scope, receive, wrapped_send)
        except asyncio.CancelledError:
            trace.transport = "aborted"
            trace.error_stage = trace.error_stage if trace.error_stage != "none" else "transport"
            trace.error_code = trace.error_code if trace.error_code != "none" else "cancelled"
            raise
        except Exception as exc:
            trace.transport = "aborted"
            if trace.error_stage == "none":
                trace.error_stage = "handler"
            if trace.error_code == "none":
                trace.error_code = f"unhandled_{type(exc).__name__}"
            if not trace.status:
                trace.status = 500
            raise
        finally:
            trace.finish()
