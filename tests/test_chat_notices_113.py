from terminator import chat_history


def test_settled_session_notices_survive_history(tmp_path, monkeypatch):
    monkeypatch.setattr(chat_history, "CHAT_DIR", tmp_path)
    notices = [{"kind": "retry", "state": "recovered", "attempt": 1}]
    chat_history.append_assistant("review", "收到", notices=notices, scope="library")
    row = chat_history.read_history("review")[-1]
    assert row["notices"] == notices


def test_empty_and_legacy_history_need_no_migration(tmp_path, monkeypatch):
    monkeypatch.setattr(chat_history, "CHAT_DIR", tmp_path)
    chat_history.append_assistant("legacy", "旧回答")
    assert "notices" not in chat_history.read_history("legacy")[-1]
