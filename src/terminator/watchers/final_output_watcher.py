from __future__ import annotations

import argparse
import hashlib
import json
import logging
import logging.handlers
import os
import sys
import time
from pathlib import Path
from typing import Any

from terminator.agent_core import TerminatorAgent
from terminator.config.settings import Settings, get_settings
from terminator.logger import DATE_FORMAT, LOG_FORMAT, get_logger
from terminator.output_naming import build_output_path

logger = get_logger("terminator.watcher")

DEFAULT_SCAN_DIR = Path("import/runs")
DEFAULT_STATE_FILE = Path("logs/watcher_state.json")
DEFAULT_LOG_DIR = Path("logs")
DEFAULT_INTERVAL = 600
FINAL_FILENAME = os.environ.get("WATCH_FILENAME", "final.xlsx")


class WatchState:

    def __init__(self, state_file: Path):
        self.state_file = Path(state_file)
        self._processed: set[str] = set()
        self._load()

    def _load(self) -> None:
        if not self.state_file.exists():
            return
        try:
            data = json.loads(self.state_file.read_text(encoding="utf-8"))
            self._processed = set(data.get("processed", []))
            logger.info("Loaded watcher state: %d processed files", len(self._processed))
        except Exception as exc:
            logger.warning("Failed to load watcher state (%s), starting fresh", exc)
            self._processed = set()

    def save(self) -> None:
        try:
            self.state_file.parent.mkdir(parents=True, exist_ok=True)
            payload = {"processed": sorted(self._processed)}
            self.state_file.write_text(
                json.dumps(payload, ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
        except Exception as exc:
            logger.error("Failed to save watcher state: %s", exc)

    def is_processed(self, key: str) -> bool:
        return key in self._processed

    def mark_processed(self, key: str) -> None:
        self._processed.add(key)
        self.save()


def compute_file_key(path: Path) -> str:
    stat = path.stat()
    raw = f"{path.resolve()}:{stat.st_size}:{stat.st_mtime}"
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:32]


def setup_logging(log_dir: Path, level: int = logging.INFO) -> None:
    log_dir = Path(log_dir)
    log_dir.mkdir(parents=True, exist_ok=True)
    log_file = log_dir / "terminator_watcher.log"

    fmt = LOG_FORMAT
    datefmt = DATE_FORMAT

    handlers: list[logging.Handler] = [logging.StreamHandler(sys.stdout)]

    file_handler = logging.handlers.TimedRotatingFileHandler(
        log_file,
        when="midnight",
        interval=1,
        backupCount=30,
        encoding="utf-8",
    )
    file_handler.setFormatter(logging.Formatter(fmt, datefmt=datefmt))
    handlers.append(file_handler)

    logging.basicConfig(level=level, format=fmt, datefmt=datefmt, handlers=handlers)
    logger.info("Watcher logging to %s", log_file)


def _suppress_known_warnings(settings: Settings) -> None:
    if not settings.es_verify_certs:
        try:
            import urllib3

            urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)
        except Exception:
            pass

    os.environ.setdefault("NUMEXPR_MAX_THREADS", "8")


def find_final_files(scan_dir: Path, filename: str = FINAL_FILENAME) -> list[Path]:
    scan_dir = Path(scan_dir)
    if not scan_dir.exists():
        logger.warning("Scan directory does not exist: %s", scan_dir)
        return []
    return sorted(scan_dir.rglob(filename))


def process_file(
    file_path: Path,
    state: WatchState,
    settings: Settings,
    recreate_index: bool = False,
) -> dict[str, Any] | None:
    key = compute_file_key(file_path)
    if state.is_processed(key):
        logger.debug("Skipping already processed file: %s", file_path)
        return None

    logger.info("Processing final output: %s", file_path)

    try:
        agent = TerminatorAgent(settings)

        logger.info("Importing into ES index '%s'", settings.es_index)
        import_result = agent.import_data(file_path, recreate_index=recreate_index)
        logger.info("Import complete: %s", import_result)

        if import_result.get("failed", 0) > 0:
            logger.error("Import had %s failures, skipping report generation", import_result["failed"])
            return {"status": "failed", "stage": "import", "result": import_result}

        output_dir = build_output_path(settings.outputs_dir)
        logger.info("Generating report into %s", output_dir)
        report_result = agent.generate_report(output_dir)
        logger.info("Report generated: %s", report_result)

        try:
            from terminator.upload import maybe_upload_report

            upload_result = maybe_upload_report(report_result, file_path, settings)
            if upload_result:
                logger.info("Report pushed to SFTP: %s", upload_result)
        except Exception as upload_exc:
            logger.error(
                "SFTP upload failed (report remains locally at %s): %s",
                output_dir,
                upload_exc,
            )

        state.mark_processed(key)
        return {"status": "success", "import": import_result, "report": report_result}
    except Exception as exc:
        logger.exception("Failed to process %s", file_path)
        return {"status": "failed", "error": str(exc)}


def scan_once(
    scan_dir: Path,
    state: WatchState,
    settings: Settings,
    recreate_index: bool = False,
) -> list[dict[str, Any]]:
    results: list[dict[str, Any]] = []
    final_files = find_final_files(scan_dir)
    if final_files:
        logger.info("Found %d final file(s) under %s", len(final_files), scan_dir)
    for file_path in final_files:
        result = process_file(file_path, state, settings, recreate_index=recreate_index)
        if result is not None:
            results.append(result)
    return results


def watch_loop(
    scan_dir: Path,
    state: WatchState,
    settings: Settings,
    interval: int,
    recreate_index: bool,
) -> None:
    logger.info(
        "Terminator watcher started: scan_dir=%s interval=%ds recreate_index=%s",
        scan_dir.resolve(),
        interval,
        recreate_index,
    )

    while True:
        try:
            scan_once(scan_dir, state, settings, recreate_index=recreate_index)
        except Exception as exc:
            logger.exception("Unexpected error in watcher loop: %s", exc)

        logger.debug("Sleeping %d seconds until next scan...", interval)
        time.sleep(interval)


def _resolve_paths(args: argparse.Namespace, settings: Settings) -> tuple[Path, Path, Path]:
    scan_dir = args.scan_dir or Path(os.environ.get("WATCH_SCAN_DIR", str(DEFAULT_SCAN_DIR)))

    state_file = args.state_file or Path(os.environ.get("WATCH_STATE_FILE", str(DEFAULT_STATE_FILE)))
    if not state_file.is_absolute():
        state_file = Path(settings.outputs_dir).parent / state_file

    log_dir = args.log_dir or Path(os.environ.get("WATCH_LOG_DIR", str(DEFAULT_LOG_DIR)))
    if not log_dir.is_absolute():
        log_dir = Path(settings.outputs_dir).parent / log_dir

    return Path(scan_dir), Path(state_file), Path(log_dir)


def run_watcher(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="terminator watch",
        description="Watch final labeling outputs and auto-generate reports.",
    )
    parser.add_argument(
        "--scan-dir",
        type=Path,
        help="Root directory to scan for final xlsx files "
        "(default: WATCH_SCAN_DIR env or import/runs)",
    )
    parser.add_argument(
        "--interval",
        type=int,
        default=int(os.environ.get("WATCH_INTERVAL", str(DEFAULT_INTERVAL))),
        help="Polling interval in seconds (default: 600)",
    )
    parser.add_argument(
        "--state-file",
        type=Path,
        help="Path to JSON state file tracking processed files "
        "(default: WATCH_STATE_FILE env or logs/watcher_state.json)",
    )
    parser.add_argument(
        "--log-dir",
        type=Path,
        help="Directory for watcher logs (default: WATCH_LOG_DIR env or logs/)",
    )
    parser.add_argument(
        "--recreate-index",
        action="store_true",
        help="Recreate the ES index before each import",
    )
    parser.add_argument(
        "--once",
        action="store_true",
        help="Run a single scan and exit instead of looping",
    )
    args = parser.parse_args(argv)

    settings = get_settings()
    scan_dir, state_file, log_dir = _resolve_paths(args, settings)

    setup_logging(log_dir)
    _suppress_known_warnings(settings)

    state = WatchState(state_file)

    if args.once:
        logger.info("Running single watcher scan...")
        scan_once(scan_dir, state, settings, recreate_index=args.recreate_index)
        return 0

    watch_loop(scan_dir, state, settings, args.interval, args.recreate_index)
    return 0

