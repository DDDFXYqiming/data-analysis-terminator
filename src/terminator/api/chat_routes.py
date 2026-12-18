from __future__ import annotations

import asyncio
import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Literal

import httpx
from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, ConfigDict, Field

from terminator import chat_history as chat_store, chat_saved_layout
from terminator.api.chat_images import BoundedChatRoute, ChatImage, MAX_IMAGES, verified_images
from terminator.api import model_service, order_evidence_reference, sidecar, trial_context
from terminator.api import response_types as responses
from terminator.api.request_log import RequestTrace, safe_token
from terminator.config import settings as runtime_settings
from terminator.config.profile import ProfileError, _find_config_file
from terminator.data.source import local
from terminator.logger import get_logger

logger = get_logger("terminator.api")


class ChatReceiptEvent(BaseModel):
    model_config = ConfigDict(extra="forbid")
    event: Literal[
        "turn_finished", "proposal_received", "proposal_blocked", "proposal_pending",
        "proposal_accepted", "proposal_rejected", "proposal_no_change", "proposal_undone",
        "proposal_redone", "proposal_saved", "proposal_expired",
    ]
    requestId: str = Field(pattern=r"^[a-f0-9]{32}$")
    turnId: str = Field(pattern=r"^[a-f0-9]{32}$")
    proposalId: str | None = Field(None, pattern=r"^[A-Za-z0-9_.:-]{1,120}$")
    stepId: str | None = Field(None, pattern=r"^[A-Za-z0-9_.:-]{1,120}$")
    draftId: str | None = Field(None, pattern=r"^[A-Za-z0-9_.:-]{1,120}$")
    saveRequestId: str | None = Field(None, pattern=r"^[a-f0-9]{32}$")
    operationId: str | None = Field(None, pattern=r"^[a-f0-9]{32}$")
    outcome: str | None = Field(None, pattern=r"^[a-z_]{1,48}$")


class ChatReceiptBatch(BaseModel):
    model_config = ConfigDict(extra="forbid")
    events: list[ChatReceiptEvent] = Field(max_length=50)


class ChatReceiptAccepted(BaseModel):
    ok: bool
    accepted: int


class ChatQueue(BaseModel):
    conversationId: str = Field(min_length=1, max_length=120)
    controlId: str = Field(pattern=r"^[a-f0-9]{32}$")
    action: Literal["steer", "followUp", "clear", "stop", "withdraw"]
    text: str = Field(default="", max_length=4000)
    messageId: str | None = Field(None, pattern=r"^[a-f0-9]{32}$")


class ChatRequest(BaseModel):
    """同一对话复用 conversationId。切换用户或方案时更换标识，按需提供编辑上下文。"""

    conversationId: str = Field(..., description="对话 id，同一段对话用同一个")
    text: str = Field(..., description="用户这一句；手动压缩时为空")
    maintenance: Literal["compact"] | None = None
    images: list[ChatImage] = Field(default_factory=list, max_length=MAX_IMAGES)
    imageService: str | None = Field(None, pattern=r"^[a-f0-9]{64}$")
    profile: str | None = Field(None, description="当前 profile")
    context: dict[str, Any] | None = Field(
        None, description="编辑器上下文（当前小节、选中的块等）"
    )


SavedLayoutReader = Callable[[str, str], list[dict]]


def _chat_payload(req: ChatRequest, profiles: Path, saved_layout: SavedLayoutReader | None = None
                  ) -> tuple[dict[str, Any], model_service.ModelTurn]:
    compact_only = req.maintenance == "compact"
    if compact_only and (req.text.strip() or req.images):
        raise HTTPException(400, "压缩不发送新消息，请清空请求正文")
    if not req.text.strip() and not compact_only and not req.images:
        raise HTTPException(400, "text 不能为空")
    if not req.conversationId.strip():
        raise HTTPException(400, "conversationId 必填")

    try:
        history = chat_store.completed_turns(req.conversationId, req.profile or "")
    except chat_store.ChatHistoryError as exc:
        raise HTTPException(400, str(exc)) from exc
    except OSError:
        history = []
    live = runtime_settings.get_settings()
    if req.images:
        if (req.context or {}).get("orderEvidenceToken") is not None:
            raise HTTPException(400, "数字依据引用仅支持文字，保留图片并改用普通对话")
        service = model_service.image_service(live)
        if service is None:
            raise HTTPException(409, "当前模型未开启图片输入，图片没有发送")
        if req.imageService != service:
            raise HTTPException(409, "模型服务已变化，请先核对图片要发往哪个模型")
    model_turn = model_service.ModelTurn(live)
    if compact_only:
        control_id = (req.context or {}).get("controlId")
        if not isinstance(control_id, str) or not re.fullmatch(r"[a-f0-9]{32}", control_id):
            raise HTTPException(400, "缺少本轮压缩操作标识")
        return {
            "conversationId": req.conversationId, "text": "", "maintenance": "compact",
            "history": history, "profile": req.profile, "context": {"controlId": control_id},
            **model_turn.selection(),
        }, model_turn

    client_context = dict(req.context or {})
    client_context.pop("orderEvidence",None)
    client_context.pop("savedLayout", None)
    client_context.pop("ruleSourceMarker", None)
    draft_receipts = client_context.get("draftReceipts")
    if isinstance(draft_receipts, list):
        client_context["draftReceipts"] = [
            {k: v for k, v in item.items() if k != "trace"} for item in draft_receipts
            if isinstance(item, dict) and (item.get("kind"), item.get("status")) != ("addSection", "已保存")
        ]
    reference=client_context.pop("orderEvidenceToken",None)
    if reference is not None:
        summary=order_evidence_reference.resolve(reference,req.profile,req.conversationId)
        control=client_context.get("controlId")
        return {
            "conversationId":req.conversationId,"text":req.text,"history":history,"profile":req.profile,
            "context":{"orderEvidence":summary,**({"controlId":control} if isinstance(control,str)
                     and re.fullmatch(r"[a-f0-9]{32}",control) else {})},
            **model_turn.selection(),
        },model_turn
    resolved_context, trial_receipt = trial_context.resolve_with_receipt(
        req.profile, req.conversationId, client_context, profiles, live
    )
    resolved_context.pop("dataEngine", None)
    if saved_layout and req.profile and not client_context.get("trialId") and not req.images:
        checked = saved_layout(req.profile, req.conversationId)
        if checked:
            resolved_context["savedLayout"] = checked
    if req.profile:
        root = profiles.resolve()
        target = root / req.profile
        if target.parent == root and target.resolve() == target and target.is_dir():
            path = _find_config_file(target, "data")
            if path and not path.is_symlink():
                from terminator.config.profile import _load_config_file

                try:
                    if local(_load_config_file(path)):
                        resolved_context["dataEngine"] = "duckdb"
                except (ValueError, ProfileError, OSError) as exc:
                    raise HTTPException(400, "当前方案的数据源配置无法读取，请检查后再对话") from exc
    payload = {
        "conversationId": req.conversationId,
        "text": req.text,
        "history": history,
        "profile": req.profile,
        "context": resolved_context,
        **model_turn.selection(),
    }
    if req.images:
        payload["images"] = verified_images(req.images)
        if not req.text.strip():
            payload["text"] = "请查看本轮附带的图片。"
    if trial_receipt is not None:
        payload["trialReceipt"] = trial_receipt
    return payload, model_turn


def _request_trace(request: Request) -> RequestTrace:
    trace = getattr(request.state, "request_trace", None)
    if not isinstance(trace, RequestTrace):
        trace = RequestTrace(request.scope)
        request.state.request_trace = trace
    return trace


def _chat_trace_metadata(req: ChatRequest, payload: dict[str, Any], trial: dict[str, str] | None) -> dict[str, str]:
    context = payload.get("context") or {}
    if "orderEvidence" in context:
        mode = "order_evidence"
    elif "planMode" in context:
        mode = "design"
    elif req.profile:
        mode = "edit"
    else:
        mode = "chat"
    if context.get("shortEdit"):
        selection = "short_edit"
    elif context.get("blockType"):
        selection = "block"
    elif context.get("sectionId"):
        selection = "section"
    elif context.get("moduleReference"):
        selection = "module"
    elif context.get("metricReference"):
        selection = "metric"
    else:
        selection = "none"
    trial_ref = "none"
    if trial:
        trial_ref = safe_token(trial.get("status"), "unknown", 32)
        if trial.get("reason"):
            trial_ref += ":" + safe_token(trial.get("reason"), "unknown", 32)
    return {
        "mode": mode,
        "selection": selection,
        "trial": trial_ref,
        "requested_model": payload["model"],
        "thinking": payload.get("thinkingLevel") or "default",
    }


def _log_chat_start(trace: RequestTrace, turn: str, meta: dict[str, str]) -> None:
    logger.info(
        "chat_round stage=start request_id=%s turn_id=%s mode=%s selection=%s trial_reference=%s requested_model=%s thinking=%s",
        trace.request_id, turn, meta["mode"], meta["selection"], meta["trial"],
        safe_token(meta["requested_model"], "-", 160), safe_token(meta["thinking"], "-", 64),
    )


@dataclass(frozen=True)
class _ChatTurn:
    payload: dict[str, Any]
    model: model_service.ModelTurn
    receipt: dict[str, Any] | None
    trace: RequestTrace
    turn_id: str

    @property
    def headers(self) -> dict[str, str]:
        return {"X-Request-ID": self.trace.request_id, "X-DAT-Turn-ID": self.turn_id}


def _begin_chat(request: Request, req: ChatRequest, profiles: Path, *, streaming: bool,
                saved_layout: SavedLayoutReader | None = None) -> _ChatTurn:
    if not streaming and req.maintenance is not None:
        raise HTTPException(400, "手动压缩仅通过流式对话入口执行")
    payload, model = _chat_payload(req, profiles, saved_layout) if saved_layout else _chat_payload(req, profiles)
    receipt = payload.pop("trialReceipt", None)
    trace = _request_trace(request)
    meta = _chat_trace_metadata(req, payload, receipt)
    turn_id = trace.begin_chat(
        mode=meta["mode"], selection=meta["selection"], trial=meta["trial"],
        requested_model=meta["requested_model"], thinking=meta["thinking"], streaming=streaming,
    )
    _log_chat_start(trace, turn_id, meta)
    if req.images:
        sidecar.require_strict_model_selection(images=True)
    else:
        sidecar.require_strict_model_selection()
    return _ChatTurn(payload, model, receipt, trace, turn_id)


def chat_router(profiles: Path, saved_layout: SavedLayoutReader | None = None) -> APIRouter:
    router = APIRouter(route_class=BoundedChatRoute)

    @router.post("/api/chat/receipts", response_model=ChatReceiptAccepted)
    def record_chat_receipts(batch: ChatReceiptBatch) -> dict[str, Any]:
        for item in batch.events:
            logger.info(
                "chat_receipt event=%s source=frontend request_id=%s turn_id=%s proposal_id=%s step_id=%s draft_id=%s save_request_id=%s operation_id=%s outcome=%s",
                item.event, item.requestId, item.turnId, item.proposalId or "-", item.stepId or "-",
                item.draftId or "-", item.saveRequestId or "-", item.operationId or "-", item.outcome or "-",
            )
        return {"ok": True, "accepted": len(batch.events)}

    @router.post("/api/chat", response_model=responses.ChatResponse)
    def chat_completion(request: Request, req: ChatRequest) -> dict[str, Any]:
        """使用 conversationId 关联会话，返回完整回复、工具列表和模型信息。需要逐步接收提案时使用 /api/chat/stream。"""
        context = _begin_chat(request, req, profiles, streaming=False, saved_layout=saved_layout)
        trace, turn = context.trace, context.turn_id
        chat_timeout = context.payload["timeoutSeconds"]

        try:
            with context.model.authorize(context.payload):
                resp = httpx.post(
                    f"{sidecar.url()}/chat",
                    json=context.payload,
                    headers=context.headers,
                    timeout=chat_timeout + 10,
                )
        except httpx.ConnectError as exc:
            trace.mark_business_error("upstream", "sidecar_unreachable")
            raise HTTPException(
                503,
                sidecar.UNAVAILABLE,
            ) from exc
        except httpx.TimeoutException as exc:
            trace.mark_business_error("upstream", "upstream_timeout")
            raise HTTPException(
                504, f"对话超时（模型超过 {int(chat_timeout)} 秒没回）"
            ) from exc

        if resp.status_code >= 400:
            trace.mark_business_error("upstream", f"sidecar_http_{resp.status_code}")
            raise HTTPException(502, context.model.error or sidecar.error_message(resp))

        data = resp.json()
        trace.complete_chat_response(data)
        out = {
            "content": data.get("content", ""),
            "model": data.get("model"),
            "thinking_level": data.get("thinking_level"),
            "toolsUsed": data.get("toolsUsed", []),
            "conversationId": req.conversationId,
        }
        if data.get("model_fallback"):
            out["model_fallback"] = True
            out["requested_model"] = data.get("requested_model")
        if context.receipt is not None:
            out["trialReceipt"] = context.receipt
        try:
            chat_store.append_user(req.conversationId, req.text, scope=req.profile or "", turn=turn,
                                   imageCount=len(req.images) or None,
                                   sensitive=bool((req.context or {}).get("trialId") or
                                                  context.payload.get("context", {}).get("orderEvidence")))
            chat_store.record_reply(
                req.conversationId, data, scope=req.profile or "", turn=turn, trial_receipt=context.receipt,
            )
        except OSError:
            logger.warning("chat history unavailable turn=%s", turn)
        return out

    @router.post(
        "/api/chat/stream",
        response_class=StreamingResponse,
        responses={200: {"content": {"application/x-ndjson": {"schema": {"type": "string"}}}}},
    )
    def chat_stream(request: Request, req: ChatRequest) -> StreamingResponse:
        """逐行返回 NDJSON 工具事件、草稿提案和回复增量。收到 done=true 才表示回复完成。响应建立后仍可能返回 error 事件。"""
        context = _begin_chat(request, req, profiles, streaming=True, saved_layout=saved_layout)
        trace, turn = context.trace, context.turn_id
        chat_timeout = context.payload["timeoutSeconds"]
        upstream = f"{sidecar.url()}/chat/stream"
        scope = req.profile or ""
        if req.maintenance is None:
            try:
                label = (req.context or {}).get("referenceLabel")
                from terminator.business_rule_audit import chat_marker

                sensitive = bool((req.context or {}).get("trialId") or
                                 context.payload.get("context", {}).get("orderEvidence"))
                observed = chat_marker((req.context or {}).get("ruleSourceMarker"), request,
                                       eligible=bool(scope and not sensitive and not req.images and 0 < len(req.text) <= 180))
                chat_store.append_user(req.conversationId, req.text, scope=scope, turn=turn, _ruleSource=observed,
                                       imageCount=len(req.images) or None,
                                       referenceLabel=label[:240] if isinstance(label, str) else None,
                                       sensitive=bool((req.context or {}).get("trialId") or
                                                  context.payload.get("context", {}).get("orderEvidence")))
            except OSError:
                logger.warning("chat history unavailable turn=%s", turn)

        track_layout = bool(scope and req.maintenance is None and not req.images
                            and not (req.context or {}).get("trialId")
                            and not context.payload.get("context", {}).get("orderEvidence"))

        async def relay():
            with context.model.authorize(context.payload):
                async for chunk in stream_events():
                    yield chunk

        async def stream_events():
            """把 sidecar 的 NDJSON 一行一行转给浏览器。

            逐行转发而不是攒起来：攒起来就又变回「等完再给」，
            这条端点的全部意义就没了。

            断流自动重试一次（issue #540）：只在**还没转出任何一行**时才重试 ——
            已经吐给浏览器的内容不能撤，重试会让模型答两遍、工具跑两遍。
            """
            proposals: dict[str, dict] = {}
            for attempt in (1, 2):
                if attempt > 1:
                    trace.add_retry()
                got_any = False
                try:
                    async with httpx.AsyncClient(timeout=chat_timeout + 10) as client, client.stream(
                        "POST", upstream, json=context.payload, headers=context.headers
                    ) as resp:
                        if resp.status_code >= 400:
                            await resp.aread()
                            trace.mark_business_error("upstream", f"sidecar_http_{resp.status_code}")
                            yield json.dumps(
                                {"error": context.model.error or sidecar.error_message(resp)},
                                ensure_ascii=False,
                            ) + "\n"
                            return
                        async for line in resp.aiter_lines():
                            if line:
                                got_any = True
                                try:
                                    evt = json.loads(line)
                                except (ValueError, TypeError):
                                    evt = None
                                if (isinstance(evt, dict) and evt.get("error") and context.model.error
                                        and evt.get("maintenance") != "compact"):
                                    evt["error"] = context.model.error
                                    line = json.dumps(evt, ensure_ascii=False)
                                if isinstance(evt, dict) and evt.get("userStopped") is True:
                                    trace.mark_cancelled("user_stop")
                                    yield line + "\n"
                                    return
                                if track_layout and isinstance(evt, dict) and not evt.get("done"):
                                    operation = evt.get("draftOp")
                                    proposal = chat_saved_layout.section_proposal(operation)
                                    if proposal:
                                        step = proposal["stepId"]
                                        if len(proposals) < chat_saved_layout.LIMIT or step in proposals:
                                            proposal = proposals.setdefault(step, proposal)
                                            if (proposal["chapterId"], proposal["title"]) == (operation["chapterId"], operation["title"].strip()):
                                                operation["savedSectionId"] = proposal["sectionId"]
                                                line = json.dumps(evt, ensure_ascii=False)
                                if isinstance(evt, dict) and evt.get("done"):
                                    if context.receipt is not None:
                                        evt["trialReceipt"] = context.receipt
                                        line = json.dumps(evt, ensure_ascii=False)
                                    if req.maintenance is None:
                                        try:
                                            chat_store.record_reply(
                                                req.conversationId, evt, scope=scope, turn=turn, trial_receipt=context.receipt,
                                                layout_proposals=list(proposals.values()) if not evt.get("error") and not evt.get("aborted") else None,
                                            )
                                        except OSError:
                                            logger.warning("chat history unavailable turn=%s", turn)
                                yield line + "\n"
                        return
                except asyncio.CancelledError:
                    trace.mark_cancelled()
                    raise
                except httpx.ConnectError:
                    if attempt == 1 and not got_any:
                        continue
                    trace.mark_business_error("upstream", "sidecar_unreachable")
                    yield json.dumps(
                        {"error": sidecar.UNAVAILABLE},
                        ensure_ascii=False,
                    ) + "\n"
                    return
                except httpx.TimeoutException:
                    if attempt == 1 and not got_any:
                        continue
                    trace.mark_business_error("upstream", "upstream_timeout")
                    yield json.dumps(
                        {"error": f"对话超时（模型超过 {int(chat_timeout)} 秒没回）"},
                        ensure_ascii=False,
                    ) + "\n"
                    return
                except httpx.HTTPError:
                    if attempt == 1 and not got_any:
                        continue
                    trace.mark_business_error("transport", "stream_interrupted")
                    yield json.dumps(
                        {"error": "对话连接中断，请重试。"},
                        ensure_ascii=False,
                    ) + "\n"
                    return

        return StreamingResponse(
            relay(),
            media_type="application/x-ndjson",
            headers={
                "Cache-Control": "no-cache, no-transform",
                "X-Accel-Buffering": "no",
                **context.headers,
            },
        )

    @router.post("/api/chat/queue")
    def change_queue(request: ChatQueue) -> dict[str, bool]:
        try:
            res = httpx.post(f"{sidecar.url()}/chat/queue", json=request.model_dump(), timeout=8)
        except httpx.HTTPError as exc:
            raise HTTPException(503, "暂时无法核对消息队列，恢复连接后请先查看当前进度") from exc
        if res.status_code >= 400:
            raise HTTPException(res.status_code, sidecar.error_message(res))
        return {"ok": True}

    @router.get("/api/chat/history")
    def chat_history(conversationId: str, profile: str | None = None) -> dict[str, Any]:
        """按会话回读对话记录（issue #536：刷新页面后前端恢复历史用）。

        行形状：{role: user, text, at} / {role: assistant, content, model?, ...meta?, at}。
        会话不存在返回空列表（不报错——首次打开就是没有历史）。
        """
        try:
            rows = chat_store.read_history(conversationId)
            if profile is not None:
                rows = [row for row in rows if row.get("scope", profile) == profile]
        except chat_store.ChatHistoryError as exc:
            raise HTTPException(400, str(exc)) from exc
        return {"conversationId": conversationId,
                "messages": [{k: v for k, v in row.items() if k not in {"_layoutProposals", "_ruleSource"}} for row in rows]}

    return router
