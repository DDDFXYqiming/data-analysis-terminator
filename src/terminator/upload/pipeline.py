from __future__ import annotations

import tempfile
from datetime import date
from pathlib import Path
from typing import Any

from terminator.logger import get_logger, log_section
from terminator.upload.naming import build_upload_filename, infer_next_seq
from terminator.upload.packer import (
    find_html_path,
    find_stats_xlsx,
    find_trace_xlsx,
    pack_report_zip,
)
from terminator.upload.sftp_uploader import SFTPUploader

logger = get_logger()


def maybe_upload_report(
    report_result: dict[str, Any],
    final_xlsx_path: Path,
    settings: Any,
) -> dict[str, Any] | None:
    if not getattr(settings, "upload_report_enabled", False):
        logger.debug("SFTP 推送已禁用 (upload_report_enabled=False)，跳过")
        return None
    host = getattr(settings, "sftp_host", "")
    if not isinstance(host, str) or not host:
        logger.warning("SFTP 推送跳过：sftp_host 未配置（本地开发或非 orchestrator 启动）")
        return None

    log_section(logger, "报告推送 SFTP 流水线 启动")

    logger.info("调用工具: terminator.upload.packer (find_html_path/find_trace_xlsx/find_stats_xlsx)")
    html_path = find_html_path(report_result)
    if html_path is None:
        logger.warning("SFTP 推送跳过：generate_report 结果中无 HTML 报告")
        return None
    final_dir = Path(final_xlsx_path).parent
    trace_path = find_trace_xlsx(final_dir, settings.sftp_trace_glob)
    stats_path = find_stats_xlsx(final_dir, settings.sftp_stats_glob)
    logger.info(f"HTML={html_path} 溯源表={trace_path} 统计表={stats_path}")

    logger.info("调用工具: pack_report_zip (打 zip 包)")
    op_date = date.today()
    with tempfile.TemporaryDirectory(prefix="dat-report-") as folder:
        local_zip = Path(folder) / "report.zip"
        pack_report_zip(html_path, trace_path, local_zip, stats_path)
        logger.info(f"打包完成: {local_zip}")

        logger.info("调用工具: SFTPUploader (list_files/infer_next_seq/upload)")
        uploader = SFTPUploader(
            host=host,
            port=getattr(settings, "sftp_port", 22),
            user=getattr(settings, "sftp_user", ""),
            password=getattr(settings, "sftp_password", ""),
            remote_dir=getattr(settings, "sftp_upload_dir", "/incoming/reports"),
        )
        try:
            existing = uploader.list_files()
            seq = infer_next_seq(existing, op_date, settings.sftp_filename_prefix)
            filename = build_upload_filename(op_date, seq, settings.sftp_filename_prefix)
            logger.info(f"SFTP 文件名: {filename} (序号 {seq})")
            remote_path = uploader.upload(local_zip, filename)
            result = {
                "filename": filename,
                "remote_path": remote_path,
                "size": local_zip.stat().st_size,
            }
            logger.info("报告已推送 SFTP: %s", result)
            log_section(logger, "报告推送 SFTP 流水线 完成")
            return result
        finally:
            uploader.close()
