from __future__ import annotations

import argparse
import hashlib
import json
import logging
import os
import sys
from pathlib import Path

logger = logging.getLogger(__name__)

DEFAULT_SCAN_DIR = Path("import/runs")
DEFAULT_STATE_FILE = Path("logs/watcher_state.json")
FINAL_FILENAME = os.environ.get("WATCH_FILENAME", "final.xlsx")


def compute_file_key(path: Path) -> str:
    stat = path.stat()
    raw = f"{path.resolve()}:{stat.st_size}:{stat.st_mtime}"
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:32]


def find_final_files(scan_dir: Path) -> list[Path]:
    if not scan_dir.exists():
        logger.warning("扫描目录不存在: %s", scan_dir)
        return []
    return sorted(scan_dir.rglob(FINAL_FILENAME))


def load_state(state_file: Path) -> set[str]:
    if not state_file.exists():
        return set()
    try:
        data = json.loads(state_file.read_text(encoding="utf-8"))
        return set(data.get("processed", []))
    except Exception as exc:
        logger.warning("加载 state 文件失败: %s", exc)
        return set()


def save_state(state_file: Path, keys: set[str]) -> None:
    state_file.parent.mkdir(parents=True, exist_ok=True)
    payload = {"processed": sorted(keys)}
    state_file.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")


def main() -> int:
    parser = argparse.ArgumentParser(description="刷新 terminator watcher state")
    parser.add_argument("--scan-dir", type=Path, default=DEFAULT_SCAN_DIR, help="final xlsx 扫描目录")
    parser.add_argument("--state-file", type=Path, default=DEFAULT_STATE_FILE, help="watcher state 文件")
    parser.add_argument("--dry-run", action="store_true", help="只展示不写入")
    parser.add_argument("--replace", action="store_true", help="用当前文件 key 完全替换 state（默认是合并）")
    args = parser.parse_args()

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")

    scan_dir = args.scan_dir
    state_file = args.state_file

    if not state_file.is_absolute():
        try:
            from terminator.config.settings import get_settings

            settings = get_settings()
            state_file = Path(settings.outputs_dir).parent / state_file
        except Exception:
            state_file = Path.cwd() / state_file

    logger.info("扫描目录: %s", scan_dir.resolve())
    logger.info("state 文件: %s", state_file.resolve())

    final_files = find_final_files(scan_dir)
    logger.info("发现 %d 个 final 文件", len(final_files))

    current_keys = {compute_file_key(p) for p in final_files}

    for p in final_files:
        key = compute_file_key(p)
        logger.info("  %s -> %s", p.relative_to(scan_dir), key)

    old_keys = load_state(state_file)
    logger.info("state 中已有 %d 个 key", len(old_keys))

    orphaned_keys = old_keys - current_keys
    if orphaned_keys:
        logger.info("%d 个旧 key 不再对应当前任何文件（将被清理，如 --replace）", len(orphaned_keys))
        for k in sorted(orphaned_keys):
            logger.info("  orphan: %s", k)

    if args.replace:
        new_keys = current_keys
    else:
        new_keys = old_keys | current_keys

    logger.info("写入后 state 将有 %d 个 key", len(new_keys))

    if args.dry_run:
        logger.info("[dry-run] 不写入文件")
        return 0

    save_state(state_file, new_keys)
    logger.info("已保存 state 文件: %s", state_file)
    return 0


if __name__ == "__main__":
    sys.exit(main())

