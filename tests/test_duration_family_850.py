from itertools import combinations
from types import SimpleNamespace

import pytest

from terminator.analysis.metrics import execution
from terminator.analysis.metrics.standalone import duration_quality_cube as cube
from terminator.analysis.metrics.standalone.elapsed_duration_audit import Module
from terminator.analysis.portable import runtime
from terminator.config.schema import MetricDefinition


FIELDS = {k: "keyword" for k in ("begin_at", "end_at", "phase", "a", "b", "c", "d", "e")}
OPTIONS = {"duration_start_field": "begin_at", "duration_end_field": "end_at", "duration_status_field": "phase",
           "duration_status_values": ["done"], "duration_limit_hours": 6}


def metric(i, axes, **params):
    return MetricDefinition(f"duration_{i}", "elapsed_duration_audit",
                            params={**OPTIONS, "duration_quality_axes": list(axes), **params})


def page(n):
    for i in range(n):
        k = i % 11
        yield {"_source": {**{f: str((i >> j) % 4) for j, f in enumerate("abcde")},
                           "begin_at": ("2024-03-01 01:00:00" if k else None),
                           "end_at": {1: None, 2: "2024-03-01 00:00:00", 3: "2024-03-01 07:00:00",
                                      4: "no-time"}.get(k, "2024-03-01 09:00:00"),
                           "phase": "done" if k != 5 else "excluded"}}


def test_shared_family_matches_independent_tables_at_every_column():
    defs = [metric(0, ["a"]), metric(1, ["a", "b"]), metric(2, ["@day", "c"]), metric(3, ["a"])]
    docs = list(page(2200))
    docs += [{"_source": {**docs[5]["_source"], "a": value}} for value in (0, False, "0", None, [], 1.25)]
    ctx = {"data_profile": {"field_types": FIELDS}}
    module = Module()
    fields = tuple(dict.fromkeys(f for d in defs for f in module.scan_fields(d)))
    consume, finish = module.record_family(defs, ctx, fields)
    for start in range(0, len(docs), 97):
        consume(docs[start:start+97])
    for defn in defs:
        expect = module.normalize_pages(defn, [docs], ctx)
        got = finish(defn.id)
        assert got == expect
        assert sum(x["count"] for x in got["quality_detail_rows"]) == len(docs)
    # Each consumer gets its own results even if two use the same dimensions.
    got = finish(defs[0].id)
    got["region_rows"][0]["total"] = -1
    assert finish(defs[3].id)["region_rows"][0]["total"] == len(docs)


def test_183_configuration_plan_has_bounded_physical_rounds():
    axes = [(x,) for x in "abcde"] + list(combinations("abcde", 2))[:7]
    ctx = {"data_profile": {"field_types": FIELDS}}
    requests = [execution._request(metric(i, axes[i % len(axes)]), ctx) for i in range(183)]
    old = execution._scan_groups(requests)
    shared = execution._scan_groups(requests, allow_duration_family=True)
    count = lambda groups: len(groups) + 183 - sum(map(len, groups.values()))
    assert count(old) == 46 and count(shared) == 12
    assert max(map(len, shared.values())) == 16
    changed = execution._request(metric(184, axes[0], duration_limit_hours=7), ctx)
    assert all(changed not in group for group in execution._scan_groups(
        [*requests, changed], allow_duration_family=True).values())


def test_group_budget_restarts_only_inside_the_same_snapshot(tmp_path, monkeypatch):
    rows = list(page(50))
    for item in rows:
        item["_source"].update(a="A", b="B")
    observed = {"opened": 0, "rounds": 0}

    class View:
        def __init__(self, es, idx):
            pass
        def __enter__(self):
            observed["opened"] += 1
            return self
        def __exit__(self, *_):
            pass
        def pages(self, body):
            observed["rounds"] += 1
            yield {"hits": {"total": {"value": len(rows), "relation": "eq"}, "hits": rows}}
        def check(self, *_):
            pass
        read = count = field_mapping = check

    monkeypatch.setattr(execution, "PointInTime", View)
    monkeypatch.setattr(cube, "MAX_GROUPS", 1)
    monkeypatch.setattr(runtime, "open_executor", lambda *_a, **_kw: object())
    monkeypatch.setattr(runtime, "run", lambda *_: {"total": len(rows), "items": [], "complete": True})
    defs = [metric(0, ["a"]), metric(1, ["b"])]
    raw = [{"id": d.id, "module": d.module, **d.params} for d in defs]
    raw.append({"id": "portable", "module": "aggregate", "measures": [{"key": "n", "op": "count"}]})
    ctx = {"profile_path": str(tmp_path), "es_index": "synthetic", "data_profile": {"field_types": FIELDS}}
    work = execution.inspect_metric_work(SimpleNamespace(), tuple(m["id"] for m in raw), raw, ctx)
    assert [(item.get("scanRound"), item.get("scanRounds")) for item in work] == [(1, 1), (1, 1), (None, None)]
    progress = []
    got = execution.execute_metrics(SimpleNamespace(), tuple(m["id"] for m in raw), raw, ctx,
                                    on_progress=lambda *args: progress.append(args[-1]))
    assert observed == {"opened": 1, "rounds": 2}
    assert any("同快照补扫 1/1" in line for line in progress)
    for d in defs:
        # Executor adds native completeness evidence; composition and counts stay exact.
        assert got[d.id]["quality_detail_rows"] == Module().normalize_pages(d, [rows], ctx)["quality_detail_rows"]
        assert got[d.id]["rowset_coverage"]["quality_detail_rows"] == "complete"


def test_unique_timestamps_decimal_scores_and_flag_order_match():
    from datetime import datetime, timedelta
    from random import Random

    ctx = {"data_profile": {"field_types": {**FIELDS, "grade": "number", "matched": "boolean"}}}
    extra = {"duration_quality_score_field": "grade", "duration_quality_matched_field": "matched"}
    defs = [metric(0, ["a", "b"], **extra), metric(1, ["@weekday", "c"], **extra)]
    rows = list(page(3_401))
    base = datetime(2024, 3, 1, 1)
    for i, hit in enumerate(rows):
        row = hit["_source"]
        start = base + timedelta(seconds=i + 5)
        row["a"] = str(i) if i % 2 else None
        if row["begin_at"]:
            row["begin_at"] = start.isoformat()
        if row["end_at"] and row["end_at"] != "no-time":
            row["end_at"] = (start + timedelta(hours=(-1, 6, 8)[i % 3])).isoformat()
        row["grade"] = [None, "4.5", "4.50000000000000000000001", "2.00000000000000000000001", "bad"][i % 5]
        row["matched"] = [True, False, None, "true"][i % 4]
    Random(850).shuffle(rows)
    module = Module()
    fields = tuple(dict.fromkeys(f for d in defs for f in module.scan_fields(d)))
    consume, finish = module.record_family(defs, ctx, fields)
    for pos in range(0, len(rows), 337):
        consume(rows[pos:pos + 337])
    assert all(finish(d.id) == module.normalize_pages(d, [rows], ctx) for d in defs)
