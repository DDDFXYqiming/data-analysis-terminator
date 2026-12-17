from fastapi import FastAPI
from fastapi.testclient import TestClient

from terminator import chat_history, chat_saved_layout as layout
from terminator.api.chat_routes import ChatRequest, _chat_payload, chat_router
from terminator.api.operations import Operations, SaveBody
from terminator.config.settings import Settings

PROFILE = "synthetic-book"
CONVERSATION = "edition-chat"
TURN = "f" * 32
STEP = "call-layout"


def proposal():
    return layout.section_proposal({"kind": "addSection", "stepId": STEP, "chapterId": "intro", "title": "借阅量"})


def body(request_id="c" * 32, conversation=CONVERSATION):
    return SaveBody(kind="body", requestId=request_id, profile=PROFILE, revision="e" * 64,
                    parts={"report": {}}, savedLayout={
                        "conversationId": conversation, "changes": [{"turnId": TURN, "stepId": STEP}]})


def report(*items, parent="intro"):
    return {"chapters": [{"id": parent, "sections": list(items)}]}


def section(one, *, title="借阅量", sid=None):
    return {"id": sid or one["sectionId"], "title": title}


def record(one, *, sensitive=False, conversation=CONVERSATION, profile=PROFILE):
    chat_history.append_user(conversation, "提议一项", scope=profile, turn=TURN, sensitive=sensitive)
    chat_history.record_reply(conversation, {"content": "待审"}, scope=profile, turn=TURN,
                             trial_receipt=None, layout_proposals=[one])


def test_real_id_parent_write_scope_and_same_name_recreated(tmp_path, monkeypatch):
    monkeypatch.setattr(chat_history, "CHAT_DIR", tmp_path)
    one = proposal()
    assert one["sectionId"] != proposal()["sectionId"]
    draft = report(section(one))
    anchor = body().savedLayout
    assert layout.verified_write(PROFILE, anchor, report(), draft, draft) is None
    record(one)
    assert layout.verified_write(PROFILE, body(conversation="another").savedLayout, report(), draft, draft) is None
    assert layout.verified_write("other-profile", anchor, report(), draft, draft) is None
    assert layout.verified_write(PROFILE, anchor, draft, draft, draft) is None
    assert layout.verified_write(PROFILE, anchor, report(), draft, report(section(one), parent="moved")) is None
    assert layout.verified_write(PROFILE, anchor, report(), draft, report(section(one, sid="manual_same_name"))) is None
    assert layout.verified_write(PROFILE, anchor, report(), report(), draft) is None
    items = layout.verified_write(PROFILE, anchor, report(), draft, draft)["records"]
    assert layout.current_records(items, draft)[0]["status"] == "current"
    assert layout.current_records(items, report(section(one, title="新名字")))[0]["status"] == "renamed"
    assert layout.current_records(items, report(section(one), parent="moved"))[0]["status"] == "moved"
    assert layout.current_records(items, report(section(one), section(one)))[0]["status"] == "ambiguous"
    assert layout.current_records(items, report(section(one, sid="manual_same_name")))[0]["status"] == "removed"
    public = layout.current_records(items, draft)[0]
    assert public["chapterPosition"] == public["sectionPosition"] == 1
    assert set(public) == {"title", "savedAt", "status", "chapter", "chapterPosition", "sectionPosition"}
    at = public["savedAt"]
    assert at.endswith("+00:00") and "T" in at


def test_private_proposal_and_op_receipt_only_published_after_done(tmp_path, monkeypatch):
    one = proposal()
    monkeypatch.setattr(chat_history, "CHAT_DIR", tmp_path / "chat")
    record(one, sensitive=True)
    assert not chat_history.layout_proposals(CONVERSATION, PROFILE, {(TURN, STEP)})
    record(one, conversation="confirmed")
    anchor = body(conversation="confirmed").savedLayout
    new = report(section(one))
    outcome = layout.verified_write(PROFILE, anchor, report(), new, new)
    receipts = Operations(tmp_path / "db")
    spec = body(conversation="confirmed")
    rejected_spec = body("a" * 32, "confirmed")
    rejected = receipts.create(rejected_spec, [])
    receipts.change(rejected["id"], "rejected", {layout.RESULT_KEY: outcome})
    assert receipts.saved_layout(PROFILE, "confirmed") == []
    pending = receipts.create(spec, [])
    public = receipts.confirm(pending["id"], pending["proof"], spec.model_dump_json(),
                              None, lambda *_: None, lambda *_: {"written": ["report.yaml"], layout.RESULT_KEY: outcome})
    assert public["result"] == {"written": ["report.yaml"]}
    assert receipts.read(pending["id"])["result"] == public["result"]
    assert receipts.saved_layout(PROFILE, "confirmed") == outcome["records"]
    assert not receipts.saved_layout(PROFILE, CONVERSATION)
    assert not receipts.saved_layout("another-profile", "confirmed")

    app = FastAPI()
    app.include_router(chat_router(tmp_path))
    browser = TestClient(app)
    listed = browser.get("/api/chat/history", params={"profile": PROFILE, "conversationId": "confirmed"}).json()
    assert "_layoutProposals" not in str(listed) and one["sectionId"] not in str(listed)


def test_only_trusted_normal_context_receives_proof(tmp_path, monkeypatch):
    from terminator.config import settings
    monkeypatch.setattr(settings, "get_settings", lambda: Settings(_env_file=None, LLM_BASE_URL="http://127.0.0.1:1/v1",
                                                                LLM_API_KEY="fixture", LLM_MODEL="loopback"))
    one = proposal()
    req = ChatRequest(conversationId=CONVERSATION, profile=PROFILE, text="核对",
                      context={"savedLayout": ["fake"], "draftReceipts": [
                          {"kind": "addSection", "status": "已保存", "title": "fake"},
                          {"kind": "addSection", "status": "待审", "trace": {"savedLayout": "client"}}]})
    checked = [{**one, "status": "current"}]
    assert _chat_payload(req, tmp_path)[0]["context"]["draftReceipts"] == [{"kind": "addSection", "status": "待审"}]
    assert "savedLayout" not in _chat_payload(req, tmp_path)[0]["context"]
    payload = _chat_payload(req, tmp_path, lambda profile, convo: checked if
                            (profile, convo) == (PROFILE, CONVERSATION) else [])[0]
    assert payload["context"]["savedLayout"] == checked
