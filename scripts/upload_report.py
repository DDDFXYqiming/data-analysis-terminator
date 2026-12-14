from __future__ import annotations

import argparse
import logging
import sys
import tempfile
from datetime import date, datetime
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
REPO_ROOT = PROJECT_ROOT.parent


def _parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="打包并上传报告 + 溯源表到 SFTP")

    src = parser.add_argument_group("源文件")
    src.add_argument("--report-dir", help="报告目录，自动查找 *.html")
    src.add_argument("--html-file", help="具体 HTML 报告文件路径")
    src.add_argument("--trace-dir", help="溯源表目录，自动查找 *溯源*.xlsx")
    src.add_argument("--trace-file", help="具体溯源表 xlsx 路径")
    src.add_argument("--stats-dir", help="统计表目录，自动查找 *统计表*.xlsx")
    src.add_argument("--stats-file", help="具体统计表 xlsx 路径")

    naming = parser.add_argument_group("命名")
    naming.add_argument("--op-date", help="操作日期 YYYY-MM-DD，默认今天")
    naming.add_argument("--seq", type=int, help="当天序号 001-999，默认自动推断")

    parser.add_argument("--output-zip", help="本地 zip 保存路径，默认用临时文件")
    parser.add_argument("--dry-run", action="store_true", help="只打包不上传")
    parser.add_argument("--keep-zip", action="store_true", help="上传后保留本地 zip（默认删除）")
    return parser.parse_args()


def _find_html(report_dir: Path | None, html_file: Path | None) -> Path:
    if html_file:
        p = Path(html_file)
        if not p.exists():
            raise FileNotFoundError(f"HTML 报告不存在: {p}")
        return p

    if report_dir:
        d = Path(report_dir)
        if not d.is_dir():
            raise NotADirectoryError(f"报告目录不存在: {d}")
        files = sorted(d.glob("*.html"))
        if not files:
            raise FileNotFoundError(f"报告目录中未找到 *.html: {d}")
        if len(files) > 1:
            logging.warning("目录中存在多个 html，将上传第一个: %s", files[0].name)
        return files[0]

    raise ValueError("必须指定 --report-dir 或 --html-file")


def _find_trace(trace_dir: Path | None, trace_file: Path | None) -> Path | None:
    if trace_file:
        p = Path(trace_file)
        if not p.exists():
            raise FileNotFoundError(f"溯源表不存在: {p}")
        return p

    if trace_dir:
        d = Path(trace_dir)
        if not d.is_dir():
            raise NotADirectoryError(f"溯源目录不存在: {d}")
        files = sorted(d.glob("*溯源*.xlsx"))
        if not files:
            logging.warning("溯源目录中未找到 *溯源*.xlsx，将只上传 HTML 报告: %s", d)
            return None
        return files[0]

    return None


def _find_stats(stats_dir: Path | None, stats_file: Path | None) -> Path | None:
    if stats_file:
        p = Path(stats_file)
        if not p.exists():
            raise FileNotFoundError(f"统计表不存在: {p}")
        return p

    if stats_dir:
        d = Path(stats_dir)
        if not d.is_dir():
            raise NotADirectoryError(f"统计表目录不存在: {d}")
        files = sorted(d.glob("*统计表*.xlsx"))
        if not files:
            logging.warning("统计表目录中未找到 *统计表*.xlsx，将不打包统计表: %s", d)
            return None
        return files[0]

    return None


def main() -> int:
    args = _parse_args()
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(name)s %(levelname)s %(message)s",
    )
    logger = logging.getLogger(__name__)

    _env_paths = [REPO_ROOT / ".env", PROJECT_ROOT / ".env"]
    try:
        from dotenv import load_dotenv

        for p in _env_paths:
            if p.exists():
                load_dotenv(p, override=False)
    except Exception:
        pass

    sys.path.insert(0, str(PROJECT_ROOT / "src"))

    from terminator.config.settings import get_settings
    from terminator.upload.naming import build_upload_filename, infer_next_seq
    from terminator.upload.packer import pack_report_zip
    from terminator.upload.sftp_uploader import SFTPUploader

    settings = get_settings()

    if not getattr(settings, "upload_report_enabled", False):
        logger.error(
            "SFTP 推送已禁用（upload_report_enabled=false）。可在 .env 里设为 true 或临时设置环境变量 UPLOAD_REPORT_ENABLED=true"
        )
        return 1

    host = getattr(settings, "sftp_host", "")
    if not host:
        logger.error(
            "SFTP 配置不完整：sftp_host 为空。请检查 .env 中的 SFTP_HOST/SFTP_PORT/SFTP_USER/SFTP_PASSWORD"
        )
        return 1

    try:
        html_path = _find_html(args.report_dir, args.html_file)
        trace_path = _find_trace(args.trace_dir, args.trace_file)
        stats_path = _find_stats(args.stats_dir, args.stats_file)
    except Exception as e:
        logger.error(str(e))
        return 1

    logger.info("HTML 报告: %s", html_path)
    logger.info("溯源表: %s", trace_path)
    logger.info("统计表: %s", stats_path)

    op_date = datetime.strptime(args.op_date, "%Y-%m-%d").date() if args.op_date else date.today()

    if args.output_zip:
        local_zip = Path(args.output_zip)
    else:
        local_zip = Path(tempfile.gettempdir()) / f"report_upload_{op_date:%Y%m%d}.zip"

    pack_report_zip(html_path, trace_path, local_zip, stats_path)
    logger.info("已打包: %s (size=%s bytes)", local_zip, local_zip.stat().st_size)

    if args.dry_run:
        logger.info("[dry-run] 不上传 SFTP")
        if not args.output_zip:
            local_zip.unlink()
        return 0

    uploader = SFTPUploader(
        host=host,
        port=getattr(settings, "sftp_port", 22),
        user=getattr(settings, "sftp_user", ""),
        password=getattr(settings, "sftp_password", ""),
        remote_dir=getattr(settings, "sftp_upload_dir", "/incoming/reports"),
    )

    try:
        if args.seq:
            seq = args.seq
        else:
            existing = uploader.list_files()
            seq = infer_next_seq(existing, op_date, settings.sftp_filename_prefix)

        filename = build_upload_filename(op_date, seq, settings.sftp_filename_prefix)
        logger.info("上传文件名: %s", filename)
        remote_path = uploader.upload(local_zip, filename)
        logger.info("上传完成: %s", remote_path)
    except Exception as e:
        logger.error("上传失败: %s", e)
        return 1
    finally:
        uploader.close()
        if not args.keep_zip and not args.output_zip:
            try:
                local_zip.unlink()
                logger.info("已删除本地临时 zip")
            except Exception:
                pass

    return 0


if __name__ == "__main__":
    sys.exit(main())

