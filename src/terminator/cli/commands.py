from __future__ import annotations

import sys
from pathlib import Path

import click

from terminator import __version__
from terminator.logger import get_logger, setup_logger

PROJECT_ROOT = Path(__file__).resolve().parents[3]
DEFAULT_OUTPUT_DIR = PROJECT_ROOT / "outputs"

logger = get_logger()


@click.group()
# 版本号从包读，不写第二份（版本随主项目走）。
# 写死过一次，结果 `--version` 报 1.0.0 而包已经是 1.1.0。
@click.version_option(version=__version__, prog_name="terminator")
def cli():
    setup_logger()


@cli.command()
@click.option("--input", "input_path", required=True, help="Path to an Excel or CSV file or directory")
@click.option("--recreate-index", is_flag=True, help="Replace the local dataset (retain previous versions) or rebuild the ES index")
@click.option("--profile", "profile_path", help="Profile directory path")
def import_cmd(input_path: str, recreate_index: bool, profile_path: str | None):
    from terminator.agent_core import TerminatorAgent

    agent = TerminatorAgent()
    result = agent.import_data(Path(input_path), recreate_index=recreate_index, profile_path=profile_path)
    click.echo(f"Import complete: {result}")


@cli.command()
@click.option("--start-date", help="Start date (YYYY-MM-DD)")
@click.option("--end-date", help="End date (YYYY-MM-DD)")
@click.option("--profile", "profile_path", help="Profile directory path")
@click.option("--no-timestamp", is_flag=True, help="Don't add timestamp to output dir")
def report(start_date: str | None, end_date: str | None, profile_path: str | None, no_timestamp: bool):
    from terminator.agent_core import TerminatorAgent
    from terminator.output_naming import build_output_path

    agent = TerminatorAgent()
    out = build_output_path(str(DEFAULT_OUTPUT_DIR), no_timestamp=no_timestamp)
    results = agent.generate_report(out, start_date, end_date, profile_path)
    click.echo(f"Report generated: {out}")
    for key, path in results.items():
        click.echo(f"  {key}: {path}")


@cli.command()
@click.option("--input", "input_path", required=True, help="Path to an Excel or CSV file or directory")
@click.option("--start-date", help="Start date (YYYY-MM-DD)")
@click.option("--end-date", help="End date (YYYY-MM-DD)")
@click.option("--profile", "profile_path", help="Profile directory path")
@click.option("--recreate-index", is_flag=True, help="Replace the local dataset (retain previous versions) or rebuild the ES index")
def run(
    input_path: str,
    start_date: str | None,
    end_date: str | None,
    profile_path: str | None,
    recreate_index: bool,
):
    from terminator.agent_core import TerminatorAgent
    from terminator.output_naming import build_output_path

    agent = TerminatorAgent()

    click.echo("Importing data...")
    result = agent.import_data(Path(input_path), recreate_index=recreate_index, profile_path=profile_path)
    click.echo(f"Import: {result}")

    click.echo("Generating report...")
    out = build_output_path(str(DEFAULT_OUTPUT_DIR))
    agent.generate_report(out, start_date, end_date, profile_path)
    click.echo(f"Report: {out}")


@cli.command()
@click.option("--scan-dir", type=Path, help="Root directory to scan for final xlsx files")
@click.option("--interval", type=int, default=600, help="Polling interval in seconds")
@click.option("--state-file", type=Path, help="Path to JSON state file tracking processed files")
@click.option("--log-dir", type=Path, help="Directory for watcher logs")
@click.option("--recreate-index", is_flag=True, help="Recreate ES index before each import")
@click.option("--once", is_flag=True, help="Run a single scan and exit")
def watch(
    scan_dir: Path | None,
    interval: int,
    state_file: Path | None,
    log_dir: Path | None,
    recreate_index: bool,
    once: bool,
):
    import os

    from terminator.watchers.final_output_watcher import run_watcher

    if scan_dir:
        os.environ["WATCH_SCAN_DIR"] = str(scan_dir)
    if state_file:
        os.environ["WATCH_STATE_FILE"] = str(state_file)
    if log_dir:
        os.environ["WATCH_LOG_DIR"] = str(log_dir)
    os.environ["WATCH_INTERVAL"] = str(interval)

    argv: list[str] = []
    if recreate_index:
        argv.append("--recreate-index")
    if once:
        argv.append("--once")

    sys.exit(run_watcher(argv))


cli.add_command(import_cmd, "import")
cli.add_command(report)
cli.add_command(run)
cli.add_command(watch)


def main():
    cli()

