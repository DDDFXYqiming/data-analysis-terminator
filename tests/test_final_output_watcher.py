from __future__ import annotations

from pathlib import Path
from unittest.mock import MagicMock

import pytest

from terminator.watchers.final_output_watcher import (
    WatchState,
    compute_file_key,
    find_final_files,
    process_file,
    scan_once,
)


class TestWatchState:
    def test_init_empty_state(self, tmp_path: Path):
        s = WatchState(tmp_path / "state.json")
        assert s.is_processed("anything") is False

    def test_mark_processed_and_persist(self, tmp_path: Path):
        path = tmp_path / "state.json"
        s = WatchState(path)
        s.mark_processed("k1")
        assert s.is_processed("k1") is True

        s2 = WatchState(path)
        assert s2.is_processed("k1") is True

    def test_corrupted_state_falls_back_to_empty(self, tmp_path: Path):
        path = tmp_path / "state.json"
        path.write_text("not valid json", encoding="utf-8")
        s = WatchState(path)
        assert s.is_processed("anything") is False
        s.mark_processed("k1")
        assert s.is_processed("k1") is True


def test_compute_file_key_uses_absolute_path(tmp_path: Path):
    f1 = tmp_path / "a.xlsx"
    f1.touch()
    key = compute_file_key(f1)
    assert compute_file_key(f1) == key
    f2 = tmp_path / "b.xlsx"
    f2.touch()
    assert compute_file_key(f2) != key


def test_find_final_files_finds_xlsx(tmp_path: Path):
    (tmp_path / "sub").mkdir()
    (tmp_path / "sub" / "final.xlsx").touch()
    (tmp_path / "sub" / "other.xlsx").touch()
    found = find_final_files(tmp_path)
    names = [p.name for p in found]
    assert names == ["final.xlsx"]


def test_find_final_files_with_custom_pattern(tmp_path: Path):
    (tmp_path / "f1.xlsx").touch()
    (tmp_path / "f2.xlsx").touch()
    found = find_final_files(tmp_path, filename="f1.xlsx")
    names = [p.name for p in found]
    assert names == ["f1.xlsx"]


def _settings_stub(tmp_path: Path) -> MagicMock:
    s = MagicMock()
    s.outputs_dir = str(tmp_path / "outputs")
    s.es_index = "example"
    s.upload_report_enabled = False
    s.sftp_host = ""
    return s


def test_process_file_skips_already_processed(tmp_path: Path):
    state = WatchState(tmp_path / "state.json")
    state.mark_processed("already-in")
    f = tmp_path / "already.xlsx"
    f.touch()
    import terminator.watchers.final_output_watcher as m

    original = m.compute_file_key
    m.compute_file_key = lambda p: "already-in"
    try:
        result = process_file(f, state, _settings_stub(tmp_path))
    finally:
        m.compute_file_key = original
    assert result is None


def test_process_file_happy_path(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    state = WatchState(tmp_path / "state.json")
    f = tmp_path / "fresh.xlsx"
    f.touch()

    agent = MagicMock()
    agent.import_data.return_value = {"total": 10, "success": 10, "failed": 0}
    agent.generate_report.return_value = {"index": Path(tmp_path / "report.html")}

    monkeypatch.setattr(
        "terminator.watchers.final_output_watcher.TerminatorAgent",
        lambda settings=None: agent,
    )

    result = process_file(f, state, _settings_stub(tmp_path))
    assert result is not None
    assert result["status"] == "success"
    assert state.is_processed(compute_file_key(f)) is True


def test_process_file_failed_import_skips_report(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    state = WatchState(tmp_path / "state.json")
    f = tmp_path / "bad.xlsx"
    f.touch()

    agent = MagicMock()
    agent.import_data.return_value = {"total": 10, "success": 5, "failed": 5}

    monkeypatch.setattr(
        "terminator.watchers.final_output_watcher.TerminatorAgent",
        lambda settings=None: agent,
    )

    result = process_file(f, state, _settings_stub(tmp_path))
    assert result is not None
    assert result["status"] == "failed"
    assert result["stage"] == "import"
    assert state.is_processed(compute_file_key(f)) is False


def test_process_file_exception_caught(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    state = WatchState(tmp_path / "state.json")
    f = tmp_path / "explodes.xlsx"
    f.touch()

    def boom(*args, **kwargs):
        raise RuntimeError("kaboom")

    monkeypatch.setattr(
        "terminator.watchers.final_output_watcher.TerminatorAgent",
        lambda settings=None: boom(),
    )

    result = process_file(f, state, _settings_stub(tmp_path))
    assert result is not None
    assert result["status"] == "failed"
    assert "kaboom" in result["error"]


def _sftp_enabled_settings(tmp_path: Path) -> MagicMock:
    s = MagicMock()
    s.outputs_dir = str(tmp_path / "outputs")
    s.es_index = "example"
    s.upload_report_enabled = True
    s.sftp_host = "fake.sftp.host"
    s.sftp_port = 22
    s.sftp_user = "u"
    s.sftp_password = "p"
    s.sftp_upload_dir = "/incoming/reports"
    return s


def test_process_file_triggers_sftp_upload(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    state = WatchState(tmp_path / "state.json")
    f = tmp_path / "fresh.xlsx"
    f.touch()

    agent = MagicMock()
    agent.import_data.return_value = {"total": 10, "success": 10, "failed": 0}
    agent.generate_report.return_value = {"index": Path(tmp_path / "report.html")}

    monkeypatch.setattr(
        "terminator.watchers.final_output_watcher.TerminatorAgent",
        lambda settings=None: agent,
    )

    uploaded = {}

    def fake_upload(report_result, final_path, settings):
        uploaded["called"] = True
        uploaded["report_result"] = report_result
        uploaded["final_path"] = final_path
        return {"filename": "report_20260618_001.zip"}

    monkeypatch.setattr("terminator.upload.maybe_upload_report", fake_upload)

    result = process_file(f, state, _sftp_enabled_settings(tmp_path))

    assert result["status"] == "success"
    assert uploaded.get("called") is True
    assert Path(uploaded["final_path"]) == f
    assert state.is_processed(compute_file_key(f)) is True


def test_process_file_upload_failure_does_not_block(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    state = WatchState(tmp_path / "state.json")
    f = tmp_path / "fresh.xlsx"
    f.touch()

    agent = MagicMock()
    agent.import_data.return_value = {"total": 10, "success": 10, "failed": 0}
    agent.generate_report.return_value = {"index": Path(tmp_path / "report.html")}

    monkeypatch.setattr(
        "terminator.watchers.final_output_watcher.TerminatorAgent",
        lambda settings=None: agent,
    )

    def boom(*args, **kwargs):
        raise RuntimeError("sftp down")

    monkeypatch.setattr("terminator.upload.maybe_upload_report", boom)

    result = process_file(f, state, _sftp_enabled_settings(tmp_path))

    assert result["status"] == "success"
    assert state.is_processed(compute_file_key(f)) is True


def test_scan_once_processes_all(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    (tmp_path / "data").mkdir()
    (tmp_path / "data" / "final.xlsx").touch()
    (tmp_path / "data" / "sub").mkdir()
    (tmp_path / "data" / "sub" / "final.xlsx").touch()

    agent = MagicMock()
    agent.import_data.return_value = {"total": 1, "success": 1, "failed": 0}
    agent.generate_report.return_value = {"index": Path(tmp_path / "r.html")}

    monkeypatch.setattr(
        "terminator.watchers.final_output_watcher.TerminatorAgent",
        lambda settings=None: agent,
    )

    state = WatchState(tmp_path / "state.json")
    results = scan_once(tmp_path / "data", state, _settings_stub(tmp_path))
    assert len(results) == 2
    assert all(r["status"] == "success" for r in results)


def test_scan_once_idempotent(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    (tmp_path / "data").mkdir()
    (tmp_path / "data" / "final.xlsx").touch()

    agent = MagicMock()
    agent.import_data.return_value = {"total": 1, "success": 1, "failed": 0}
    agent.generate_report.return_value = {"index": Path(tmp_path / "r.html")}
    monkeypatch.setattr(
        "terminator.watchers.final_output_watcher.TerminatorAgent",
        lambda settings=None: agent,
    )

    state = WatchState(tmp_path / "state.json")
    first = scan_once(tmp_path / "data", state, _settings_stub(tmp_path))
    second = scan_once(tmp_path / "data", state, _settings_stub(tmp_path))
    assert len(first) == 1
    assert len(second) == 0

