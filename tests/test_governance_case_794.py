from __future__ import annotations


import pytest

from terminator.analysis.metrics.result_contract import describe
from terminator.analysis.metrics.standalone import duplicate_groups, similar_review
from terminator.analysis.metrics.standalone.duplicate_exact import ExactPolicy
from terminator.config.schema import MetricDefinition


SIMILAR = {"duplicate_key": "province_grid_raw", "duplicate_similar_summary": True,
           "duplicate_similar_method": "adjacent_edit_strict", "similarity_threshold": .9,
           "province_field": "region", "grid_field": "grid", "theme_field": "theme",
           "content_field": "written", "record_field": "rid", "top_size": 1}
EXACT = {"duplicate_key": "province_grid_raw", "duplicate_theme_attribution": True,
         "time_field": "created", "duplicate_month_field": "period",
         "province_field": "region", "grid_field": "grid", "theme_field": "theme",
         "content_field": "written", "record_field": "rid", "object_field": "object",
         "fallback_objects": ["fallback"]}
FIELDS = {"written": "text", **dict.fromkeys(("region", "grid", "theme", "rid", "created", "period", "object"), "keyword")}


def test_adjacent_strict_lengths_edges_and_display_cap(monkeypatch):
    src = {"field_types": FIELDS}
    policy = ExactPolicy.parse(SIMILAR)

    def run(raw, params=SIMILAR):
        review = similar_review.Review(similar_review.Rules.parse(params, policy, src), None, 4)
        for grid, values in raw:
            for written in values:
                review.add({}, {"region": "北", "theme": "分类", "grid": grid, "written": written})
        return review.finish(lambda *_: pytest.fail("旧代表法不能用于相邻模式"))

    data = [
        ("01", ["a" * 20, "a" * 18 + "cc", "a" * 20]),  # Exactly .90; one duplicate.
        ("02", ["a" * 11, "a" * 12, "a" * 11 + "b"]),  # 11 excluded; 12 included.
        ("03", ["a" * 91, "a" * 90, "a" * 89 + "b"]),  # 91 excluded; 90 included.
        ("04", ["2" + "a" * 19, "1" + "z" * 19, "0" + "a" * 19]),  # Similar endpoints are not adjacent.
    ]
    result = run(data)
    summary = result["similar_review"]
    assert (summary["short_content"], summary["long_content"], summary["exact_copies"]) == (1, 1, 1)
    assert (summary["candidate_groups"], summary["candidate_pairs"], summary["display_omitted"]) == (2, 2, 1)
    assert summary["status"] == "ok"
    assert result["similar_dimension_rows"][0]["max_similarity"] == 89 / 90
    assert result == run([(grid, list(reversed(rows))) for grid, rows in reversed(data)])
    monkeypatch.setattr(similar_review, "_MAX_EDIT_WORK", 600)
    capped = run(data)
    assert capped["similar_review"]["status"] == "partial"
    assert capped["similar_review"]["comparison_omitted"] > 0
    assert capped["similar_dimension_rows"] == []


def test_raw_repeat_modal_ties_and_per_record_flags_without_raw_values():
    def run(items):
        metric = MetricDefinition("exact", "duplicate_groups", params=EXACT)
        return duplicate_groups.Module().normalize_pages(
            metric, [[{"_source": row} for row in items]], {"data_profile": {"field_types": FIELDS}})
    def row(n, theme, obj, period="2026-01", text="unpublished synthetic fact", region="北"):
        return dict(region=region, grid="001", theme=theme, object=obj, rid=f"synthetic-private-{n}",
                    written=text, period=period, created=period + f"-0{n}T01:00:00")
    rows = [row(1, "B", "real"), row(2, "A", "fallback"), row(3, "A", "real", "2026-03"),
            row(4, "B", "real"), row(5, "A", "real", region="南"), row(6, "B", "real", text="unpublished synthetic fact ")]
    got = run(rows)
    assert got["exact_attribution_groups"] == run(list(reversed(rows)))["exact_attribution_groups"]
    assert got["exact_attribution_groups"] == [dict(group_id="组-00001", province="北", month=None,
                                                    group_theme="A", involved_rows=4, leave_one_excess=3,
                                                    distinct_created=4, distinct_months=2, distinct_orders=4)]
    rows_by_label = {(r["theme"], r["state"]): r["involved_rows"] for r in got["exact_attribution_rows"]}
    assert rows_by_label == {("A", "matched"): 1, ("A", "unmatched"): 1, ("B", "matched"): 2}
    assert got["province_overview_rows"][0]["unmatched_duplicate_rows"] == 1
    assert got["province_overview_rows"][0]["unmatched_duplicate_pct"] == 25
    assert "unpublished synthetic fact" not in str(got)
    assert "synthetic-private-" not in str(got)
    shape = describe("duplicate_groups", EXACT)
    assert set(shape["rowSets"]["exact_attribution_groups"]) == set(got["exact_attribution_groups"][0])
