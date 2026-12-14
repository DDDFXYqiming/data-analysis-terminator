from __future__ import annotations

import zipfile
from pathlib import Path

from terminator.logger import get_logger

logger = get_logger()


def find_html_path(report_result: dict) -> Path | None:
    for value in report_result.values():
        if isinstance(value, (str, Path)) and str(value).endswith(".html"):
            return Path(value)
    return None


def _attachment(directory: Path, pattern: str) -> Path | None:
    directory = Path(directory)
    if not pattern or not directory.is_dir():
        return None
    if Path(pattern).name != pattern or not pattern.lower().endswith(".xlsx"):
        raise ValueError("附件匹配规则须是当前目录的 .xlsx 文件名模式")
    return next((p for p in sorted(directory.glob(pattern))
                 if p.is_file() and not p.is_symlink() and not p.name.startswith("~$")), None)


def find_trace_xlsx(final_dir: Path, pattern: str = "*溯源*.xlsx") -> Path | None:
    return _attachment(final_dir, pattern)


def find_stats_xlsx(final_dir: Path, pattern: str = "*统计表*.xlsx") -> Path | None:
    return _attachment(final_dir, pattern)


def pack_report_zip(
    html_path: Path,
    trace_path: Path | None,
    dest_zip: Path,
    stats_path: Path | None = None,
) -> Path:
    html_path = Path(html_path)
    dest_zip = Path(dest_zip)
    dest_zip.parent.mkdir(parents=True, exist_ok=True)

    with zipfile.ZipFile(dest_zip, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.write(html_path, html_path.name)
        logger.info("打包报告: %s", html_path.name)
        if trace_path and Path(trace_path).exists():
            zf.write(trace_path, Path(trace_path).name)
            logger.info("打包溯源: %s", Path(trace_path).name)
        else:
            logger.warning("溯源表缺失，跳过: trace=%s", trace_path)
        if stats_path and Path(stats_path).exists():
            zf.write(stats_path, Path(stats_path).name)
            logger.info("打包统计表: %s", Path(stats_path).name)
        else:
            logger.warning("统计表缺失，跳过: stats=%s", stats_path)

    return dest_zip

