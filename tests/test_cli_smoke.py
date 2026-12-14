from __future__ import annotations

from click.testing import CliRunner

from terminator.cli.commands import cli


def _run_help(args: list[str]) -> None:
    runner = CliRunner()
    result = runner.invoke(cli, args + ["--help"])
    assert result.exit_code == 0, result.output
    assert "Usage" in result.output or "用法" in result.output


def test_cli_root_help():
    _run_help([])


def test_import_help():
    _run_help(["import"])


def test_report_help():
    _run_help(["report"])


def test_run_help():
    _run_help(["run"])


def test_watch_help():
    _run_help(["watch"])

