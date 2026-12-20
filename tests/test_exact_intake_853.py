from contextlib import ExitStack
from types import SimpleNamespace

import duckdb
import pytest

from terminator.analysis.metrics import execution
from terminator.analysis.metrics.standalone import duplicate_intake as intake
from terminator.analysis.metrics.standalone._record_scan import RecordCollector
from terminator.analysis.portable import AnalysisSpec, duckdb as local
from terminator.analysis.portable import exact_keys, statistics
from terminator.analysis.portable.query import bind
from terminator.config.schema import MetricDefinition
from terminator.progress import PreviewCancelled

TYPES = dict(period="keyword", branch="keyword", loan="keyword", note="text", permission="keyword")
PERMIT = {"field": "permission", "op": "eq", "value": "public"}
KEYS = ("period", "branch", "loan", "note")
ROWS = [
    ("2026-01", "East", "0001", "长" * 16000, "public"),
    ("2026-01", "West", "0001", "长" * 16000, "public"),
    ("2026-01", "West", "1", "长" * 15999 + "末", "public"),
    ("2026-01", "West", "1", "长" * 16000, "public"),
    ("2026-02", "East", "0001", "other", "public"),
    ("2026-02", "East", None, "", "public"),
    ("2026-02", "East", " ", None, "public"),
    ("", "East", "0001", None, "public"),
    ("2026-02", "East", "denied", "not seen", "private"),
]


def populate(db, rows):
    db.execute("CREATE TABLE records (c0 VARCHAR,c1 VARCHAR,c2 VARCHAR,c3 VARCHAR,c4 VARCHAR)")
    db.executemany("INSERT INTO records VALUES (?,?,?,?,?)", rows)


def audit(db):
    job = intake.Audit(intake.Rules(KEYS))
    path = job.keys.scratch.name
    loan_rows = db.execute("SELECT c0,c1,c2,c3 FROM records WHERE c4='public'").fetchall()
    job.consume([{"_source":dict(zip(KEYS, row, strict=True))} for row in loan_rows])
    return job.finish("borrowing"), path


def test_inventory_matches_sql_without_adding_monthly_counts(tmp_path, monkeypatch):
    monkeypatch.setattr("tempfile.tempdir", str(tmp_path))
    with duckdb.connect(":memory:") as db:
        populate(db, ROWS)
        results, scratch = audit(db)
        globally = db.execute("""
            SELECT COUNT(*),COUNT(DISTINCT c2) FILTER (WHERE trim(c2)<>''),
                   COUNT(*) FILTER (WHERE c2 IS NULL OR trim(c2)='')
            FROM records WHERE c4='public'
        """).fetchone()
        grouped = db.execute("""
            SELECT c0, COUNT(DISTINCT c2) FILTER (WHERE trim(c2)<>''),
                   COUNT(DISTINCT (c1,c2)) FILTER (WHERE c1 IS NOT NULL AND trim(c2)<>''),
                   COUNT(DISTINCT c3) FILTER (WHERE trim(c3)<>'')
            FROM records WHERE c4='public' AND c0<>'' GROUP BY c0 ORDER BY c0
        """).fetchall()
    from pathlib import Path

    assert not Path(scratch).exists()
    summary, = results["intake_summary_rows"]
    assert (summary["observed_rows"], summary["global_distinct_ids"], summary["missing_id_rows"]) == globally == (8, 2, 2)
    assert summary["global_id_excess"] == 4 and summary["distinct_ids"] == 3
    month_rows = results["intake_month_rows"]
    assert [(r["month"], r["distinct_ids"], r["regional_distinct_ids"], r["distinct_texts"])
            for r in month_rows if r["month"]] == grouped
    assert month_rows[-1]["month"] is None and month_rows[-1]["distinct_ids"] is None


def test_full_keys_cross_old_composite_boundary_or_fail_closed(monkeypatch, tmp_path):
    monkeypatch.setattr("tempfile.tempdir", str(tmp_path))
    monkeypatch.setattr(local, "MAX_COMPOSITE_KEYS", 3)
    monkeypatch.setattr(statistics, "MAX_COMPOSITE_KEYS", 3)
    measures = [{"key": key, "op": op, "keys": ["loan"]} for key, op in (
        ("unique", "key_distinct"), ("extra", "extra_rows"), ("missing", "key_missing"))]
    ctx = {"data_profile": {"field_types": TYPES, "row_filters": [PERMIT]}}
    with duckdb.connect(":memory:") as db:
        populate(db, ROWS)
        for dims, expected in (([], [(2, 4, 2)]),
                               ([{"key": "branch", "field": "branch"}], [(1, 2, 2), (2, 1, 0)])):
            spec = AnalysisSpec.model_validate({"dimensions": dims, "measures": measures})
            result = local.execute_records(bind(spec, ctx), "records", TYPES, db, engine="duckdb", version=1)
            assert result["complete"] is True and result["approximate"] is False and result["total"] == 8
            assert [tuple(row[key] for key in ("unique","extra","missing")) for row in result["items"]] == expected
        monkeypatch.setattr(exact_keys, "MAX_OBSERVATIONS", 8)
        assert local.execute_records(bind(spec, ctx), "full", TYPES, db, engine="duckdb", version=1)["total"] == 8
        monkeypatch.setattr(exact_keys, "MAX_OBSERVATIONS", 7)
        with pytest.raises(ValueError, match="行数超限.*未返回部分"):
            local.execute_records(bind(spec, ctx), "full", TYPES, db, engine="duckdb", version=1)
    assert not list(tmp_path.glob("terminator-exact-*"))


def test_temp_disk_byte_limits_cancel_and_retry(tmp_path, monkeypatch):
    monkeypatch.setattr("tempfile.tempdir", str(tmp_path))
    monkeypatch.setattr(exact_keys, "MAX_DISK_BYTES", 8192)
    with duckdb.connect(":memory:") as db:
        populate(db, ROWS)
        with pytest.raises(ValueError, match="运行资源预算"):
            audit(db)
        assert not list(tmp_path.glob("terminator-exact-*"))
        monkeypatch.setattr(exact_keys, "MAX_DISK_BYTES", 1024**2)
        monkeypatch.setattr(intake, "MAX_BYTES", 20)
        with pytest.raises(ValueError, match="完整读取预算"):
            audit(db)
        assert not list(tmp_path.glob("terminator-exact-*"))
        monkeypatch.setattr(intake, "MAX_BYTES", 1024**2)
        results, _ = audit(db)
        assert results["intake_summary_rows"][0]["global_distinct_ids"] == 2

    def collector():
        store = exact_keys.ExactKeys()
        return RecordCollector(lambda _: store.add([(0,0,b"temp",1)]), lambda: {}, store.close)

    def request(metric, build):
        return SimpleNamespace(definition=MetricDefinition(metric, "fixture"),
                               module=SimpleNamespace(record_collector=build), record_scope=None, context={}, body={"_source":["safe"]})

    def pages(*_):
        yield {"hits":{"total":{"value":1,"relation":"eq"},"hits":[{}]}}

    monkeypatch.setattr(execution, "scroll_pages", pages)
    x = request("first", lambda *_: collector())

    def abort(*_):
        raise PreviewCancelled("synthetic cancel")

    # The first collector is already registered even if the partner's
    # constructor fails; a cancellation during processing closes both.
    for y in (request("second", abort), request("second", lambda *_: RecordCollector(abort, lambda: {}))):
        with pytest.raises(PreviewCancelled, match="synthetic cancel"), ExitStack() as resources:
            execution._normalize_scanned(None, "fixture", x, {}, None, 0, 2, partners=(y,), collector_stack=resources)
        assert not list(tmp_path.glob("terminator-exact-*"))

    with ExitStack() as resources:
        done, finishes = execution._normalize_scanned(None, "fixture", x, {}, None, 0, 2,
                             partners=(request("second", lambda *_: collector()),), collector_stack=resources)
        assert list(tmp_path.glob("terminator-exact-*"))
        late = finishes["second"]()
    assert done == late == {} and not list(tmp_path.glob("terminator-exact-*"))
