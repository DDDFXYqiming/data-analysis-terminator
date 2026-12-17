from fastapi import HTTPException
import pytest

from importlib import import_module

api = import_module("terminator.api.app")
from terminator.api.model_service import candidate, ModelTurn
from terminator.config import settings


def config(**overrides):
    values={"LLM_BASE_URL":"http://127.0.0.1:1/v1","LLM_MODEL":"local-fixture","LLM_API_KEY":"synthetic",**overrides}
    return settings.Settings(_env_file=None,**values)


def test_effective_limits_validate_before_authorizing_model():
    with pytest.raises(HTTPException):
        candidate(config(),{"LLM_CONTEXT_WINDOW":"8000"})
    changed=candidate(config(),{"LLM_CONTEXT_WINDOW":"24000"})
    assert ModelTurn(changed).selection()["contextWindow"]==24000


def test_manual_compaction_forwards_no_draft_notes_tools_or_trial_data(monkeypatch):
    history=[{"user":"等门店确认分母", "assistant":"没有改动"}]
    monkeypatch.setattr(settings,"get_settings",lambda:config(LLM_CONTEXT_WINDOW=8192))
    monkeypatch.setattr(api.chat_store,"completed_turns",lambda conversation,scope:history)
    def no_trial(*a,**kw):
        raise AssertionError("manual compaction opened a trial data lookup")
    monkeypatch.setattr(api.trial_context,"resolve_with_receipt",no_trial)
    request=api.ChatRequest(conversationId="synthetic-scope",text="",profile="shop",
        maintenance="compact",context={"controlId":"a"*32,"trialId":"synthetic-receipt",
                                       "draftChapters":[{"title":"TEMP_DRAFT"}]})
    payload,_=api._chat_payload(request)
    assert payload["context"]=={"controlId":"a"*32}
    assert payload["contextWindow"]==8192
    assert payload["history"]==history
    with pytest.raises(HTTPException) as e:
        api._chat_payload(request.model_copy(update={"text":"not a maintenance request"}))
    assert e.value.status_code==400


def test_cold_history_does_not_drop_earlier_rows_after_big_completed_exchange(monkeypatch, tmp_path):
    store=api.chat_store
    monkeypatch.setattr(store,"CHAT_DIR",tmp_path)
    conv="cold-proof"
    store.append_user(conv,"以前的有效条件",turn="early",scope="shop")
    store.append_assistant(conv,"确认需要沿用",turn="early",scope="shop")
    store.append_user(conv,"HEAD"+"x"*60000+"TAIL",turn="huge",scope="shop")
    store.append_assistant(conv,"片段"+"a"*30000+"最后",turn="huge",scope="shop",restoredTurns=2)
    store.append_user(conv,"TRIAL_SUPPRESSED",turn="trial",scope="shop",sensitive=True)
    store.append_assistant(conv,"TRIAL_ONLY_RESULT",turn="trial",scope="shop")
    store.append_user(conv,"TRIAL_LEGACY_QUESTION",turn="legacy",scope="shop")
    store.append_assistant(conv,"TRIAL_LEGACY_ANSWER",turn="legacy",scope="shop",trialReceipt={"status":"attached"})
    store.append_user(conv,"OTHER_SCOPE",turn="foreign",scope="another")
    store.append_assistant(conv,"OTHER_ANSWER",turn="foreign",scope="another")
    pair=store.completed_turns(conv,"shop")
    assert pair[0]["assistant"]=="确认需要沿用" and len(pair)==2
    assert pair[1]["user"].startswith("HEAD") and pair[1]["user"].endswith("TAIL")
    assert "冷恢复省略" in pair[1]["user"] and len(pair[1]["user"])<=12000
    assert len(pair[1]["assistant"])<=12000
    assert "TRIAL" not in repr(pair) and "OTHER" not in repr(pair)
    assert any(row.get("restoredTurns")==2 for row in store.read_history(conv))
    assert "x"*60000 in repr(store.read_history(conv))
