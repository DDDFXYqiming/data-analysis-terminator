from __future__ import annotations

import importlib
import os
import sys
from pathlib import Path

import pytest


@pytest.fixture()
def commands_module(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.delenv("WATCH_SCAN_DIR", raising=False)
    monkeypatch.delenv("WATCH_STATE_FILE", raising=False)
    monkeypatch.delenv("WATCH_LOG_DIR", raising=False)
    monkeypatch.delenv("WATCH_INTERVAL", raising=False)
    sys.modules.pop("terminator.cli.commands", None)
    return importlib.import_module("terminator.cli.commands")


def test_cli_group_registered(commands_module):
    cli = commands_module.cli
    assert "watch" in cli.commands
    assert "import" in cli.commands
    assert "report" in cli.commands
    assert "run" in cli.commands


def test_watch_propagates_env_vars(monkeypatch: pytest.MonkeyPatch, tmp_path: Path):
    captured: dict[str, str] = {}

    def fake_run_watcher(argv):
        captured["argv"] = argv
        captured.update(os.environ)
        return 0

    monkeypatch.setattr("terminator.watchers.final_output_watcher.run_watcher", fake_run_watcher)

    scan = tmp_path / "scan"
    state = tmp_path / "state.json"
    log = tmp_path / "logs"
    scan.mkdir()

    from click.testing import CliRunner

    runner = CliRunner()
    result = runner.invoke(
        sys.modules["terminator.cli.commands"].cli,
        [
            "watch",
            "--scan-dir",
            str(scan),
            "--state-file",
            str(state),
            "--log-dir",
            str(log),
            "--interval",
            "123",
            "--recreate-index",
            "--once",
        ],
    )
    assert result.exit_code == 0, result.output

    assert os.environ["WATCH_SCAN_DIR"] == str(scan)
    assert os.environ["WATCH_STATE_FILE"] == str(state)
    assert os.environ["WATCH_LOG_DIR"] == str(log)
    assert os.environ["WATCH_INTERVAL"] == "123"

    assert "--recreate-index" in captured["argv"]
    assert "--once" in captured["argv"]


def test_watch_default_interval(monkeypatch: pytest.MonkeyPatch):
    captured: list[str] = []

    def fake_run_watcher(argv):
        captured.append(str(os.environ.get("WATCH_INTERVAL", "<unset>")))
        return 0

    monkeypatch.setattr("terminator.watchers.final_output_watcher.run_watcher", fake_run_watcher)
    monkeypatch.delenv("WATCH_INTERVAL", raising=False)

    from click.testing import CliRunner

    runner = CliRunner()
    result = runner.invoke(sys.modules["terminator.cli.commands"].cli, ["watch"])
    assert result.exit_code == 0, result.output
    assert captured[0] == "600"

