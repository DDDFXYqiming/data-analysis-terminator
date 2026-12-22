from collections import Counter
from contextlib import ExitStack
from datetime import datetime, timedelta, timezone
from decimal import Decimal, localcontext
from itertools import product
from types import SimpleNamespace

import pytest

from terminator.analysis.metrics import execution
from terminator.analysis.metrics.standalone import duplicate_groups, elapsed_duration_audit as duration
from terminator.config.schema import MetricDefinition

_DURATION_BASE = {
    "duration_start_field": "start", "duration_end_field": "end", "duration_status_field": "phase",
    "duration_status_values": ["done"], "duration_limit_hours": 6,
    "duration_region_field": "zone", "duration_quality_score_field": "grade",
}
_DURATION_DATA = {"field_types": {"start": "keyword", "end": "keyword", "phase": "keyword",
                                  "extra": "keyword", "zone": "keyword", "topic": "keyword",
                                  "flag": "keyword", "grade": "number"}}


@pytest.mark.parametrize("offset", ("UTC", "+08:00", "-05:30", "+14:00"))
def test_second_resolution_fast_path_matches_old_clock_contract(offset):
    delta = timedelta(minutes=duration.offset_minutes(offset))
    values = ("2024-03-01T01:00:00", " 2024-03-01 01:00:00 ", "2023-02-29 00:00:00",
              "0001-01-01 00:00:00", "9999-12-31 23:59:59", "2024-03-01 24:00:00",
              "2024/3/1 1:00:00", "2024.3.1 1:00", "2024-03-01", "2024-03-01T01:00:00.123",
              "2024-03-01T01:00:00.1234", "2024-03-01T01:00:00Z", "2024-03-01T01:00:00+14:30",
              "20240301010000", 20240301010000, "－2024-03-01 01:00:00", [], None,
              datetime(2024, 3, 1, 1), datetime(2024, 3, 1, 1, tzinfo=timezone.utc))
    for value in values:
        result = duration._time(value, offset, delta)
        assert result == duration._time(value, offset), (value, result)


def duration_hits():
    base = datetime(2024, 2, 29, 23, 58)
    scores = (None, "1.000000000000000000001", "4.500000000000000000001", Decimal("2.123456789123"), "5", "6")
    for i in range(222):
        start = base + timedelta(seconds=i)
        end = start + timedelta(microseconds=(i % 5 - 1) * 3_600_000_000)
        fmt = lambda value: value.isoformat(timespec="seconds")
        yield {"_source": {"start": fmt(start) if i % 7 else None, "end": fmt(end) if i % 11 else "invalid",
                           "phase": "skip" if i % 13 == 0 else "done", "zone": f"Z{i % 3}", "topic": f"T{i % 7}",
                           "grade": scores[i % len(scores)], "flag": "yes" if i % 2 else "other", "extra": ""}}


def test_base_preparation_shares_even_with_optional_flags_distribution_and_missing(monkeypatch):
    hits = list(duration_hits())
    scope = {"data_profile": _DURATION_DATA}
    m = duration.Module()
    specs = ({"duration_quality_axes": ["zone", "topic"]},
             {"duration_quality_axes": ["@day", "zone"], "duration_quality_matched_field": "flag",
              "duration_quality_matched_values": ["yes"]},
             {"duration_quality_axes": ["zone"], "duration_quality_region_missing": True,
              "duration_quality_missing_fields": ["extra"], "duration_distribution_edges": ["1", "6"]})
    ds = [MetricDefinition(f"d{i}", m.module, params={**_DURATION_BASE, **opt}) for i, opt in enumerate(specs)]
    independent = [m.normalize_pages(d, [hits[:71], hits[71:]], scope) for d in ds]
    collections = [m.record_collector(d, scope) for d in ds]
    calls = Counter()
    parse = duration._time
    def monitor(value, basis, delta=None):
        calls["time"] += 1
        return parse(value, basis, delta)
    monkeypatch.setattr(duration, "_time", monitor)
    consumers = [(c, frozenset(m.scan_fields(d)), c.shared_page.key) for d, c in zip(ds, collections, strict=True)]
    for page in (hits[:71], hits[71:]):
        execution._consume_shared_scan(page, consumers)
    assert calls["time"] == 2 * len(hits)
    assert [c.finish() for c in collections] == independent
    assert independent[0]["quality_summary_rows"][0]["matched"] is None
    assert independent[1]["quality_summary_rows"][0]["matched"] == len(hits) // 2
    missing = independent[2]["quality_region_missing_rows"]
    assert sum(row["missing_count"] for row in missing if row["field"] == "extra") == len(hits)
    assert sum(row["count"] for row in independent[2]["duration_distribution_rows"]) == len(hits)


def test_fused_dimensions_share_updates_without_reordering_decimal_scores():
    hits, ctx, m = list(duration_hits()), {"data_profile": _DURATION_DATA}, duration.Module()
    defs = [MetricDefinition(f"d{i}", m.module, params={**_DURATION_BASE, "duration_quality_axes": axes})
            for i, axes in enumerate((["zone"], ["zone", "topic"], ["topic", "zone"], ["@day", "zone"], ["zone"]))]
    fields = list(dict.fromkeys(f for d in defs for f in m.scan_fields(d)))
    for ordered in (hits, hits[::-1]):
        with localcontext() as precision:
            precision.prec = 12
            consume, finish = m.record_family(defs, ctx, fields)
            consume(ordered[:75])
            consume(ordered[75:])
            for d in defs:
                assert finish(d.id) == m.normalize_pages(d, [ordered], ctx)
                counts = finish(d.id)["quality_summary_rows"][0]
                assert counts["count"] == len(hits)
                assert counts["completed"] == sum(i % 13 != 0 for i in range(len(hits)))
                assert counts["low_score"] == sum(i % 6 in (1, 3) for i in range(len(hits)))


_SOURCE_FIELDS = ("body", "grid", "theme", "device", "site", "when", "id", "period")
_EXACT_BASE = {
    **dict(zip(duplicate_groups._EXACT_FIELDS, _SOURCE_FIELDS, strict=True)),
    "duplicate_key": "province_grid_raw", "duplicate_theme_attribution": True,
}
_JOINT = {"duplicate_joint_review": True, "duplicate_joint_fragment": "check", "duplicate_joint_short_max": 12,
          "duplicate_joint_public_regions": ["N", "S"], "duplicate_joint_public_themes": ["x", "y"]}


def jobs():
    m = duplicate_groups.Module()
    ctx = {"data_profile": {"field_types": dict.fromkeys(_SOURCE_FIELDS, "keyword")}, "snapshot": object()}
    ordinary = MetricDefinition("ordinary", m.module, params=_EXACT_BASE)
    signal = MetricDefinition("signals", m.module, params={**_EXACT_BASE, **_JOINT})
    return [SimpleNamespace(definition=d, context=ctx, body=m.build_query(d, ctx), record_scope=None)
            for d in (signal, ordinary)]


def text_hits():
    return [{"_source": {"body": s, "grid": g, "theme": t, "device": "sample", "site": site,
                         "when": f"2024-{p}-01T01:00:00", "id": str(i), "period": f"2024-{p}"}}
            for i, (site, g, t, p, s) in enumerate(product(("N", "S"), ("g",), ("x", "y"), ("01", "02"),
                                                         ("check", "check ", "check", "unique "+("u"*14))))]


def test_shared_exact_store_writes_once_and_each_consumer_keeps_its_own_result(monkeypatch):
    source, m, pair = text_hits(), duplicate_groups.Module(), jobs()
    expected = [m.normalize_pages(j.definition, [source], j.context) for j in pair]
    Raw = duplicate_groups.ExactRows
    counts = Counter()
    class Counted(Raw):
        def __init__(self):
            super().__init__()
            counts["open"] += 1
        def add_page(self, records):
            counts["written"] += len(records)
            super().add_page(records)
        def close(self):
            counts["close"] += 1
            super().close()
    monkeypatch.setattr(duplicate_groups, "ExactRows", Counted)
    with ExitStack() as stack:
        leases = duplicate_groups.shared_exact_stores(pair, stack)
        coll = [stack.enter_context(m.record_collector(j.definition,
                   {**j.context, "_scan_exact_store": leases[j.definition.id]})) for j in pair]
        for page in (source[:12], source[12:]):
            for c in coll:
                c.consume(page)
        assert [c.finish() for c in coll] == expected
        assert counts == {"open": 1, "written": len(source)}
    assert counts == {"open": 1, "written": len(source), "close": 1}


@pytest.mark.parametrize("changed", ("snapshot", "profile", "scope", "query", "projection", "key-policy", "similar"))
def test_exact_index_never_joins_different_scope_rules_or_reader(changed):
    signal, exact = jobs()
    if changed == "snapshot":
        exact.context = {**exact.context, "snapshot": object()}
    if changed == "profile":
        exact.context = {**exact.context, "data_profile": {**exact.context["data_profile"]}}
    if changed == "scope":
        exact.record_scope = SimpleNamespace(where=("restricted",), timezone="UTC")
    if changed == "query":
        exact.body = {**exact.body, "query": {"term": {"site": "N"}}}
    if changed == "projection":
        exact.body = {**exact.body, "_source": exact.body["_source"] + ["other"]}
    if changed in ("key-policy", "similar"):
        override = {"duplicate_min_repeats": 3} if changed == "key-policy" else {"duplicate_similar_summary": True}
        exact.definition = MetricDefinition("ordinary", "duplicate_groups", params={**_EXACT_BASE, **override})
    with ExitStack() as stack:
        assert duplicate_groups.shared_exact_stores([signal, exact], stack) == {}


def test_pinned_exact_store_stack_closes_on_interrupted_reduction(monkeypatch):
    original = duplicate_groups.ExactRows
    reasons = []
    class Tracked(original):
        def close(self):
            reasons.append("closed")
            super().close()
    monkeypatch.setattr(duplicate_groups, "ExactRows", Tracked)
    class StopRequested(RuntimeError):
        pass
    with pytest.raises(StopRequested), ExitStack() as stack:
        pairs = jobs()
        leases = duplicate_groups.shared_exact_stores(pairs, stack)
        c = stack.enter_context(duplicate_groups.Module().record_collector(
            pairs[1].definition, {**pairs[1].context, "_scan_exact_store": leases["ordinary"]}))
        c.consume(text_hits())
        raise StopRequested()
    assert reasons == ["closed"]
