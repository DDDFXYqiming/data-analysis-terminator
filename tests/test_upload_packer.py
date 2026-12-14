from __future__ import annotations

import zipfile
from pathlib import Path

from terminator.upload.packer import (
    find_html_path,
    find_stats_xlsx,
    find_trace_xlsx,
    pack_report_zip,
)


class TestFindHtmlPath:
    def test_finds_html(self):
        result = {"daily_report_md": Path("/tmp/r.md"), "index": Path("/tmp/report.html")}
        assert find_html_path(result) == Path("/tmp/report.html")

    def test_finds_html_any_key(self):
        result = {"html_output": Path("/tmp/x.html")}
        assert find_html_path(result) == Path("/tmp/x.html")

    def test_no_html_returns_none(self):
        result = {"daily_report_md": Path("/tmp/r.md")}
        assert find_html_path(result) is None

    def test_accepts_str_path(self):
        result = {"index": "/tmp/report.html"}
        assert find_html_path(result) == Path("/tmp/report.html")

    def test_empty_result(self):
        assert find_html_path({}) is None


class TestFindTraceXlsx:
    def test_finds_trace(self, tmp_path: Path):
        final_dir = tmp_path / "final"
        final_dir.mkdir()
        (final_dir / "final.xlsx").touch()
        (final_dir / "借阅溯源.xlsx").touch()
        result = find_trace_xlsx(final_dir)
        assert result is not None
        assert result.name == "借阅溯源.xlsx"

    def test_no_trace_returns_none(self, tmp_path: Path):
        final_dir = tmp_path / "final"
        final_dir.mkdir()
        (final_dir / "final.xlsx").touch()
        assert find_trace_xlsx(final_dir) is None

    def test_nonexistent_dir_returns_none(self, tmp_path: Path):
        assert find_trace_xlsx(tmp_path / "nonexistent") is None


class TestFindStatsXlsx:
    def test_finds_stats(self, tmp_path: Path):
        final_dir = tmp_path / "final"
        final_dir.mkdir()
        (final_dir / "final.xlsx").touch()
        stats = final_dir / "6月22日图书借阅类别统计表.xlsx"
        stats.touch()
        result = find_stats_xlsx(final_dir)
        assert result is not None
        assert result.name == "6月22日图书借阅类别统计表.xlsx"

    def test_finds_stats_different_date(self, tmp_path: Path):
        final_dir = tmp_path / "final"
        final_dir.mkdir()
        stats = final_dir / "12月1日图书借阅类别统计表.xlsx"
        stats.touch()
        assert find_stats_xlsx(final_dir).name == stats.name

    def test_no_stats_returns_none(self, tmp_path: Path):
        final_dir = tmp_path / "final"
        final_dir.mkdir()
        (final_dir / "final.xlsx").touch()
        assert find_stats_xlsx(final_dir) is None

    def test_does_not_match_trace(self, tmp_path: Path):
        final_dir = tmp_path / "final"
        final_dir.mkdir()
        (final_dir / "借阅溯源.xlsx").touch()
        assert find_stats_xlsx(final_dir) is None


class TestPackReportZip:
    def test_packs_html_and_trace(self, tmp_path: Path):
        html = tmp_path / "报告.html"
        html.write_text("<html>report</html>")
        trace = tmp_path / "借阅溯源.xlsx"
        trace.write_bytes(b"fake-xlsx")
        dest = tmp_path / "out.zip"

        pack_report_zip(html, trace, dest)

        assert dest.exists()
        with zipfile.ZipFile(dest) as zf:
            names = zf.namelist()
        assert "报告.html" in names
        assert "借阅溯源.xlsx" in names

    def test_packs_html_only_when_trace_missing(self, tmp_path: Path):
        html = tmp_path / "报告.html"
        html.write_text("<html>report</html>")
        dest = tmp_path / "out.zip"

        pack_report_zip(html, None, dest)

        with zipfile.ZipFile(dest) as zf:
            names = zf.namelist()
        assert names == ["报告.html"]

    def test_packs_html_only_when_trace_nonexistent(self, tmp_path: Path):
        html = tmp_path / "报告.html"
        html.write_text("<html>report</html>")
        dest = tmp_path / "out.zip"

        pack_report_zip(html, tmp_path / "不存在.xlsx", dest)

        with zipfile.ZipFile(dest) as zf:
            names = zf.namelist()
        assert names == ["报告.html"]

    def test_preserves_original_names(self, tmp_path: Path):
        html = tmp_path / "sub" / "2026年6月17日图书馆借阅日报.html"
        html.parent.mkdir(parents=True)
        html.write_text("<html>x</html>")
        dest = tmp_path / "out.zip"

        pack_report_zip(html, None, dest)

        with zipfile.ZipFile(dest) as zf:
            assert zf.namelist() == ["2026年6月17日图书馆借阅日报.html"]

    def test_packs_html_trace_and_stats(self, tmp_path: Path):
        html = tmp_path / "报告.html"
        html.write_text("<html>report</html>")
        trace = tmp_path / "借阅溯源.xlsx"
        trace.write_bytes(b"fake-trace")
        stats = tmp_path / "6月22日图书借阅类别统计表.xlsx"
        stats.write_bytes(b"fake-stats")
        dest = tmp_path / "out.zip"

        pack_report_zip(html, trace, dest, stats)

        with zipfile.ZipFile(dest) as zf:
            names = sorted(zf.namelist())
        assert names == sorted(
            [
                "报告.html",
                "借阅溯源.xlsx",
                "6月22日图书借阅类别统计表.xlsx",
            ]
        )

    def test_packs_stats_none_by_default(self, tmp_path: Path):
        html = tmp_path / "报告.html"
        html.write_text("<html>report</html>")
        trace = tmp_path / "借阅溯源.xlsx"
        trace.write_bytes(b"fake-trace")
        dest = tmp_path / "out.zip"

        pack_report_zip(html, trace, dest)

        with zipfile.ZipFile(dest) as zf:
            names = zf.namelist()
        assert "6月22日图书借阅类别统计表.xlsx" not in names

    def test_omits_stats_when_nonexistent(self, tmp_path: Path):
        html = tmp_path / "报告.html"
        html.write_text("<html>report</html>")
        dest = tmp_path / "out.zip"

        pack_report_zip(html, None, dest, tmp_path / "不存在.xlsx")

        with zipfile.ZipFile(dest) as zf:
            assert zf.namelist() == ["报告.html"]

