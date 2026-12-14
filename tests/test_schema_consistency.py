from __future__ import annotations

from terminator.config.schema import ReportData


class TestReportDataStructure:

    def test_report_data_instantiation(self):
        data = ReportData()
        assert data.total == 0
        assert data.date_range == ("", "")
        assert isinstance(data.l1_dist, dict)
        assert isinstance(data.daily_counts, dict)

    def test_report_data_has_all_expected_fields(self):
        data = ReportData()
        expected_fields = [
            "total",
            "labeled_total",
            "unlabeled_count",
            "date_range",
            "l1_dist",
            "l2_dist",
            "l2_map",
            "emotion_dist",
            "service_type_dist",
            "daily_counts",
            "daily_negative_ratio",
            "anomaly_dates",
            "daily_detail",
            "campaign_dist",
            "l1_evidence",
            "provinces",
            "paid_nonpaid",
            "biz_type_dist",
            "age",
            "gender_dist",
            "implicit",
            "monthly",
            "refund_escalate",
            "insight_dimension",
            "duration",
            "raw",
        ]
        for field_name in expected_fields:
            assert hasattr(data, field_name), f"Missing field: {field_name}"

    def test_nested_dataclasses(self):
        from terminator.config.schema import AgeData, DurationStats, ImplicitData, MonthlyData, ProvinceData

        assert ProvinceData().name == ""
        assert AgeData().unknown == 0
        assert MonthlyData().months == []
        assert ImplicitData().by_l2 == {}
        assert DurationStats().mean_minutes == 0.0

