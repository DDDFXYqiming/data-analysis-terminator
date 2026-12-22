from fractions import Fraction
from unicodedata import normalize

import duckdb
import pytest

from terminator.analysis.metrics.execution import reusable_result
from terminator.analysis.metrics.result_contract import column, composition_fields, describe
from terminator.analysis.metrics.standalone import result_projection as projection
from terminator.analysis.metrics.standalone import similar_review as sim
from terminator.analysis.metrics.standalone.duplicate_exact import ExactPolicy
from terminator.analysis.metrics.standalone.duplicate_groups import _cluster_candidates

FIELDS = {"region": "keyword", "entity_id": "keyword", "topic": "keyword", "content": "text"}
OPTIONS = {sim.SUMMARY: True, sim.METHOD: sim.ADJACENT, sim.BUDGETED: True, sim.SPILL: True, sim.ONLY: True}


def review(rows, **options):
    params = {**OPTIONS, **options}
    policy = ExactPolicy.parse(params)
    rules = sim.Rules.parse(params, policy, {"field_types": FIELDS})
    stat = sim.Review(rules, None, policy.min_chars)
    try:
        for text, topic in rows:
            stat.add({}, {"region": "A", "entity_id": "grid", "topic": topic, "content": text})
        return stat.finish(_cluster_candidates)
    finally:
        stat.close()


def distance(a, b):
    dp = [[i + j for j in range(len(b) + 1)] for i in range(len(a) + 1)]
    for i in range(1, len(a) + 1):
        for j in range(1, len(b) + 1):
            dp[i][j] = min(dp[i - 1][j] + 1, dp[i][j - 1] + 1, dp[i - 1][j - 1] + (a[i - 1] != b[j - 1]))
    return dp[-1][-1]


@pytest.mark.parametrize(
    "a,b",
    [
        ("AAAAAAAAAAA甲", "AAAAAAAAAAA乙"),
        ("AAAAAAAAAAA1", "AAAAAAAAAAA2"),
        ("AAAAAAAAAAAé", "AAAAAAAAAAAe\u0301"),
        ("AAAAAAAAAAA🙂", "AAAAAAAAAAA🙃"),
        ("AAAAAAA👩‍🔧A", "AAAAAAA👩‍💻B"),
        ("AAAAAAAAAAAa", "AAAAAAAAAAAb"),
    ],
)
def test_historical_duckdb_byte_numerator_and_reference_character_numerator(a, b):
    con = duckdb.connect()
    raw = con.execute("select levenshtein(?, ?)", [a, b]).fetchone()[0]
    con.close()
    for mode, numerator in ((sim.CHARACTERS, distance(a, b)), (sim.LEGACY_BYTES, raw)):
        score = 1 - Fraction(numerator, max(len(a), len(b)))
        config = {sim.DISTANCE: mode, sim.MIN_LENGTH: 1, "similarity_threshold": 0.65}
        data = review([(a, "known"), (b, "known")], **config)
        totals = data["similar_review"]
        assert totals["candidate_pairs"] == int(score > Fraction(65, 100))
        if totals["candidate_pairs"]:
            assert data["similar_dimension_rows"][0]["max_similarity"] == float(score)
        assert totals["denominator_unit"] == "unicode_codepoints"
    assert (
        review([("AAAAAAAAAAA甲", "known"), ("AAAAAAAAAAA乙", "known")], **{sim.DISTANCE: sim.LEGACY_BYTES})[
            "similar_review"
        ]["candidate_pairs"]
        == 0
    )


def test_scope_and_optional_text_conversion_charge_only_eligible_and_keep_real_zeros():
    raw = [
        ("AAAAAAAAAAAé", "live"),
        ("aaaaaaaaaaae\u0301", "live"),
        ("aaaaaaaaaaax", "live"),
        ("short", "live"),
        ("b" * 100, "live"),
        ("AAAAAAAAAAA甲", "unknown"),
        ("AAAAAAAAAAA乙", "pending"),
        ("ignored", None),
    ]
    data = review(
        raw,
        **{
            sim.EXCLUDE: ["unknown", "pending"],
            sim.CASEFOLD: True,
            sim.NORMALIZATION: "nfc",
            "similarity_threshold": 0.75,
            sim.DISTANCE: sim.LEGACY_BYTES,
        },
    )
    total = data["similar_review"]
    assert (total["observed"], total["scope_excluded"], total["scope_eligible"], total["missing_key"]) == (
        8,
        2,
        5,
        1,
    )
    assert (total["compared"], total["exact_copies"], total["short_content"], total["long_content"]) == (
        2,
        1,
        1,
        1,
    )
    assert total["work_units"] == 1 + len(normalize("NFC", raw[1][0].casefold()).encode()) * len(
        raw[2][0].encode()
    )
    assert data["similar_dimension_rows"][0]["candidate_pairs"] == 1
    assert review(raw, **{sim.INCLUDE: ["other"]})["similar_review"]["scope_excluded"] == 7
    with pytest.raises(ValueError, match="主题筛选"):
        review(raw, **{sim.INCLUDE: ["live"], sim.EXCLUDE: ["live"]})


def test_bounded_requested_capacity_must_match_current_verified_cache(monkeypatch):
    records = [("AAAAAAAAAAA" + str(i), "known") for i in range(10)]
    high = {sim.WORK: 1_600_000_000}
    monkeypatch.setenv("DAT_SIMILAR_MAX_WORK_UNITS", "2000000000")
    data = review(records, **high)
    assert data["similar_review"]["work_limit"] == 1_600_000_000 and reusable_result(data)
    monkeypatch.setenv("DAT_SIMILAR_MAX_WORK_UNITS", "1000000000")
    assert not reusable_result(data)
    low = review(records, **high)
    assert low["similar_review"]["work_limit"] == 1_000_000_000
    assert low["similar_review"]["work_requested"] == 1_600_000_000
    monkeypatch.setenv("DAT_SIMILAR_MAX_WORK_UNITS", "2000000000")
    assert not reusable_result(low)
    monkeypatch.setenv("DAT_SIMILAR_MAX_WORK_UNITS", "5000000001")
    with pytest.raises(ValueError, match="DAT_SIMILAR_MAX_WORK_UNITS"):
        review(records, **high)


def test_declared_parent_rollup_keeps_int_max_nulls_units_and_rejects_partial():
    fields = composition_fields(describe("duplicate_groups", OPTIONS), "similar_dimension_rows")
    selected = ("province", "theme", "month", "window", "candidate_pairs", "max_similarity")
    columns = {k: fields[k] for k in selected}
    config = {
        "projection_rollup": {
            "group_by": ["province"],
            "measures": {"candidate_pairs": "sum", "max_similarity": "max"},
        }
    }
    groups, ops = projection.rollup_spec(config, columns)
    rows = [
        {
            "province": "A",
            "theme": tag,
            "month": None,
            "window": "combined",
            "candidate_pairs": n,
            "max_similarity": q,
        }
        for tag, n, q in [("known", 2, 0.9), ("other", 0, None)]
    ]
    source = {"similar_dimension_rows": rows, "rowset_coverage": {"similar_dimension_rows": "complete"}}
    ready = projection.project_declared(source, "similar_dimension_rows", columns, "similar", {})
    out = projection.rollup(ready, columns, groups, ops)
    assert out["rows"] == [{"province": "A", "candidate_pairs": 2, "max_similarity": 0.9}] and isinstance(
        out["rows"][0]["candidate_pairs"], int
    )
    open_rows = projection.project_declared(
        {**source, "rowset_coverage": {"similar_dimension_rows": "limited"}},
        "similar_dimension_rows",
        columns,
        "similar",
        {},
    )
    assert projection.rollup(open_rows, columns, groups, ops)["rows"] == []
    empty_max = {"rows": [{**rows[0], "max_similarity": None}], "complete": True}
    assert projection.rollup(empty_max, columns, groups, ops)["rows"][0]["max_similarity"] is None
    with pytest.raises(ValueError):
        projection.rollup_spec(
            {"projection_rollup": '{"group_by":["province","province"],"measures":{}}'}, columns
        )
