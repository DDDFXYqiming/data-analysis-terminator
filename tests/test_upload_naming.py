from __future__ import annotations

from datetime import date

import pytest

from terminator.upload.naming import build_upload_filename, infer_next_seq


class TestBuildFilename:
    def test_basic_format(self):
        name = build_upload_filename(date(2026, 6, 18), 1)
        assert name == "report_20260618_001.zip"

    def test_seq_padding(self):
        assert build_upload_filename(date(2026, 6, 18), 42) == "report_20260618_042.zip"
        assert build_upload_filename(date(2026, 6, 18), 999) == "report_20260618_999.zip"

    def test_date_format(self):
        assert build_upload_filename(date(2026, 12, 1), 1) == "report_20261201_001.zip"

    def test_seq_out_of_range(self):
        with pytest.raises(ValueError):
            build_upload_filename(date(2026, 6, 18), 0)
        with pytest.raises(ValueError):
            build_upload_filename(date(2026, 6, 18), 1000)


class TestInferNextSeq:
    def test_empty_returns_1(self):
        assert infer_next_seq([], date(2026, 6, 18)) == 1

    def test_none_today_returns_1(self):
        existing = [
            "report_20260617_001.zip",
            "report_20260617_003.zip",
        ]
        assert infer_next_seq(existing, date(2026, 6, 18)) == 1

    def test_today_max_plus_1(self):
        existing = [
            "report_20260618_001.zip",
            "report_20260618_003.zip",
            "report_20260618_002.zip",
        ]
        assert infer_next_seq(existing, date(2026, 6, 18)) == 4

    def test_ignores_non_matching(self):
        existing = [
            "weekly_20260618_001.zip",
            "daily_20260618_001.zip",
            "report_20260618.txt",
            "report_previous_20260618_001.zip",
            "random_file.xlsx",
            ".example.xxx.sftptempfile",
        ]
        assert infer_next_seq(existing, date(2026, 6, 18)) == 1

    def test_mixed_today_and_other_days(self):
        existing = [
            "report_20260617_005.zip",
            "report_20260618_002.zip",
            "report_20260616_001.zip",
        ]
        assert infer_next_seq(existing, date(2026, 6, 18)) == 3



def test_profile_prefix_is_literal_and_scoped():
    day = date(2026, 6, 18)
    names = ["lib.a_20260618_003.zip", "libXa_20260618_007.zip"]
    assert infer_next_seq(names, day, "lib.a") == 4
    assert build_upload_filename(day, 4, "lib.a") == "lib.a_20260618_004.zip"
    with pytest.raises(ValueError):
        build_upload_filename(day, 1, "../private")
