import asyncio
import logging

from fastapi import FastAPI, Request
from fastapi.responses import StreamingResponse
from fastapi.testclient import TestClient

from terminator.api.request_log import RequestLogMiddleware, RequestTrace


def _stream_app(chunks: list[bytes], status: int = 200) -> FastAPI:
    app = FastAPI()
    app.add_middleware(RequestLogMiddleware)

    @app.post("/api/chat/stream")
    async def stream(request: Request) -> StreamingResponse:
        trace: RequestTrace = request.state.request_trace
        trace.begin_chat(
            mode="edit", selection="block", trial="attached",
            requested_model="provider/model", thinking="low", streaming=True,
        )

        async def body():
            for chunk in chunks:
                yield chunk

        return StreamingResponse(body(), status_code=status, media_type="application/x-ndjson")

    return app


def test_normal_request_logs_route_not_query_and_returns_request_id(caplog):
    caplog.set_level(logging.INFO, logger="terminator.api")
    app = FastAPI()
    app.add_middleware(RequestLogMiddleware)

    @app.get("/api/items/{item}")
    def item(item: str):
        return {"ok": True}

    response = TestClient(app).get("/api/items/a?token=do-not-log")
    assert response.status_code == 200
    request_id = response.headers["x-request-id"]
    summary = next(line for line in caplog.messages if "route=/api/items/{item}" in line)
    assert f"id={request_id}" in summary
    assert "status=200 transport=complete business=not_applicable" in summary
    assert "do-not-log" not in caplog.text
    assert "?token" not in caplog.text


def test_stream_summary_tracks_first_event_tools_retries_and_success(caplog):
    caplog.set_level(logging.INFO, logger="terminator.api")
    events = [
        b'{"tool":"list_metrics","stepId":"call-1","stepState":"running"}\n',
        b'{"tool":"list_metrics","stepId":"call-1","stepState":"done","stepMs":12,"stepOutcome":"ok"}\n',
        b'{"draftOp":{"kind":"renameNode","stepId":"call-2"}}\n',
        b'{"done":true,"model":"provider/actual","thinking_level":"low"}\n',
    ]
    client = TestClient(_stream_app(events))
    response = client.post("/api/chat/stream", json={"text": "private body"})
    assert response.status_code == 200
    assert response.headers["x-request-id"]
    assert len(response.headers["x-dat-turn-id"]) == 32
    summary = next(line for line in caplog.messages if "request id=" in line)
    assert "status=200 transport=complete business=success" in summary
    assert "retries=0 error_stage=none error_code=none" in summary
    assert "proposals=1 tools=1 tool_failures=0" in summary
    assert "first_event_ms=-" not in summary
    tool = next(line for line in caplog.messages if line.startswith("chat_tool "))
    assert "category=read outcome=ok" in tool
    proposal = next(line for line in caplog.messages if line.startswith("chat_proposal "))
    assert "kind=renameNode" in proposal
    assert "private body" not in caplog.text


def test_stream_business_error_after_200_is_not_success(caplog):
    caplog.set_level(logging.INFO, logger="terminator.api")
    chunks = [b'{"delta":"hi"}\n', b'{"error":"secret upstream reason","errorCode":"model_failed"}\n']
    response = TestClient(_stream_app(chunks)).post("/api/chat/stream", json={})
    assert response.status_code == 200
    summary = next(line for line in caplog.messages if "request id=" in line)
    assert "business=error" in summary
    assert "error_stage=stream error_code=model_failed" in summary
    assert "secret upstream reason" not in caplog.text


def test_stream_missing_done_is_reported_as_incomplete(caplog):
    caplog.set_level(logging.INFO, logger="terminator.api")
    response = TestClient(_stream_app([b'{"delta":"partial"}\n'])).post("/api/chat/stream", json={})
    assert response.status_code == 200
    summary = next(line for line in caplog.messages if "request id=" in line)
    assert "business=error" in summary
    assert "error_stage=stream error_code=missing_done" in summary


def test_cancelled_stream_is_not_logged_as_success(caplog):
    caplog.set_level(logging.INFO, logger="terminator.api")
    trace = RequestTrace({"type": "http", "method": "POST", "path": "/api/chat/stream"})
    trace.begin_chat(
        mode="edit", selection="block", trial="none",
        requested_model="provider/model", thinking="default", streaming=True,
    )
    trace.mark_cancelled()
    trace.finish()
    summary = next(line for line in caplog.messages if "request id=" in line)
    assert "business=cancelled" in summary
    assert "error_stage=stream error_code=client_disconnect" in summary
    assert "business=success" not in summary


def test_acknowledged_user_stop_is_not_a_transport_error(caplog):
    caplog.set_level(logging.INFO, logger="terminator.api")
    trace = RequestTrace({"type": "http", "method": "POST", "path": "/api/chat/stream"})
    trace.begin_chat(mode="edit", selection="block", trial="none",
                     requested_model="fixture/not-a-real-model", thinking="default", streaming=True)
    trace.mark_cancelled("user_stop")
    # If the browser also closes its socket before the terminal frame, retain the cause.
    trace.mark_cancelled()
    trace.finish()
    summary = next(line for line in caplog.messages if "request id=" in line)
    assert "business=cancelled" in summary
    assert "error_stage=stream error_code=user_stop" in summary
