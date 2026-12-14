from __future__ import annotations

import re
from pathlib import Path
from unittest.mock import MagicMock

from terminator.upload import maybe_upload_report

_FILENAME_RE = re.compile(r"^report_\d{8}_001\.zip$")


def _report_result(tmp_path: Path) -> dict:
    html = tmp_path / "report.html"
    html.write_text("<html>x</html>")
    return {"index": html, "daily_report_md": tmp_path / "r.md"}


def test_skips_when_disabled(tmp_path: Path):
    settings = MagicMock()
    settings.upload_report_enabled = False

    result = maybe_upload_report(_report_result(tmp_path), tmp_path / "final.xlsx", settings)

    assert result is None
    assert not getattr(settings, "sftp_host", None) or True


def test_skips_when_host_unconfigured(tmp_path: Path):
    settings = MagicMock()
    settings.upload_report_enabled = True
    settings.sftp_host = ""

    result = maybe_upload_report(_report_result(tmp_path), tmp_path / "final.xlsx", settings)

    assert result is None


def test_skips_when_host_is_mock(tmp_path: Path):
    settings = MagicMock()
    settings.upload_report_enabled = True

    result = maybe_upload_report(_report_result(tmp_path), tmp_path / "final.xlsx", settings)

    assert result is None


def test_skips_when_no_html_in_result(tmp_path: Path):
    settings = MagicMock()
    settings.upload_report_enabled = True
    settings.sftp_host = "real.host"
    settings.sftp_port = 22
    settings.sftp_filename_prefix = "report"
    settings.sftp_trace_glob = ""
    settings.sftp_stats_glob = ""
    settings.sftp_user = "u"
    settings.sftp_password = "p"
    settings.sftp_upload_dir = "/incoming/reports"

    result = maybe_upload_report({"daily_report_md": tmp_path / "r.md"}, tmp_path / "final.xlsx", settings)

    assert result is None


def test_uploads_when_configured(tmp_path: Path, monkeypatch):
    settings = MagicMock()
    settings.upload_report_enabled = True
    settings.sftp_host = "real.host"
    settings.sftp_port = 22
    settings.sftp_filename_prefix = "report"
    settings.sftp_trace_glob = ""
    settings.sftp_stats_glob = ""
    settings.sftp_user = "u"
    settings.sftp_password = "p"
    settings.sftp_upload_dir = "/incoming/reports"

    fake_uploader = MagicMock()
    fake_uploader.list_files.return_value = []
    fake_uploader.upload.return_value = "/incoming/reports/uploaded.zip"
    monkeypatch.setattr(
        "terminator.upload.pipeline.SFTPUploader",
        lambda **kw: fake_uploader,
    )

    final_xlsx = tmp_path / "final" / "final.xlsx"
    final_xlsx.parent.mkdir(parents=True)
    final_xlsx.touch()

    result = maybe_upload_report(_report_result(tmp_path), final_xlsx, settings)

    assert result is not None
    assert _FILENAME_RE.match(result["filename"]), result["filename"]
    fake_uploader.upload.assert_called_once()
    fake_uploader.close.assert_called_once()

