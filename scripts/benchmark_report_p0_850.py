"""Run one public synthetic P0 report via its normal formal job and download routes.

Usage: PYTHONPATH=src:. python scripts/benchmark_report_p0_850.py SCRATCH ROWS [--reuse]
Use a disposable Elasticsearch on 127.0.0.1; the script creates and drops a unique
synthetic index. The --reuse test also creates and removes its own limited user.
Set DAT_850_SYNTHETIC_ES_URL and DAT_850_SYNTHETIC_ES_PASSWORD for that instance.
"""

import io
import os
import sys
from collections import Counter
from contextlib import contextmanager
from fractions import Fraction
from importlib import import_module
from itertools import combinations
from math import isclose
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event, Thread
from time import monotonic, process_time, sleep
from urllib.parse import quote, urlsplit
from uuid import uuid4

import duckdb
from docx import Document
from elasticsearch import Elasticsearch, helpers
from fastapi.testclient import TestClient
from openpyxl import load_workbook


@contextmanager
def probe(root):
    stop = Event()
    out = {"temp_disk_bytes": 0, "named_intake_disk_bytes": 0, "rss_kib": 0}

    def sample():
        while not stop.is_set():
            try:
                status = Path("/proc/self/status").read_text().splitlines()
                rss = int(next(x.split()[1] for x in status if x.startswith("VmRSS:")))
                out["rss_kib"] = max(rss, out["rss_kib"])
            except (OSError, StopIteration):
                pass
            files = {}
            intake = 0
            for path in root.rglob("*"):
                if path.name not in ("keys.sqlite3", "ordered.sqlite"):
                    continue
                try:
                    st = path.stat()
                    files[st.st_dev, st.st_ino] = st.st_blocks * 512
                    if path.name == "keys.sqlite3":
                        intake += st.st_blocks * 512
                except OSError:
                    continue
            for fd in Path("/proc/self/fd").iterdir():
                try:
                    target = os.readlink(fd)
                    # SQLite may use a Linux O_TMPFILE with no etilqs_ name.
                    if "etilqs_" in target or (
                        "/#" in target and target.endswith(" (deleted)")
                    ):
                        st = fd.stat()
                        files[st.st_dev, st.st_ino] = st.st_blocks * 512
                except OSError:
                    continue
            out["temp_disk_bytes"] = max(out["temp_disk_bytes"], sum(files.values()))
            out["named_intake_disk_bytes"] = max(out["named_intake_disk_bytes"], intake)
            stop.wait(0.15)

    clock, cpu = monotonic(), process_time()
    sampler = Thread(target=sample, daemon=True)
    sampler.start()
    try:
        yield out
    finally:
        stop.set()
        sampler.join()
        out["wall_seconds"] = round(monotonic() - clock, 3)
        out["cpu_seconds"] = round(process_time() - cpu, 3)


AXES = ["lab", "color", "kind", "bay", "grade"]
NAMES = [(a,) for a in AXES] + list(combinations(AXES, 2))[:7]
FIELDS = {
    **dict.fromkeys(
        [
            "begin_at",
            "end_at",
            "phase",
            "site",
            "grid",
            "kind",
            "object_code",
            "day",
            "period",
            "loan",
            *AXES,
        ],
        "keyword",
    ),
    "note": "text",
}


def row(i):
    kind = i % 11
    lab = [str((i >> j) % 4) for j in range(5)]
    return {
        **dict(zip(AXES, lab, strict=True)),
        "begin_at": None if kind == 0 else "2024-03-01 01:00:00",
        "end_at": None
        if kind == 1
        else "2024-03-01 00:00:00"
        if kind == 2
        else "2024-03-01 07:00:00"
        if kind == 3
        else "2024-03-01 09:00:00",
        "phase": "skip" if kind == 4 else "done",
        "site": f"S{i % 4}",
        "grid": f"G{i % 19 if i % 13 == 0 else 0}",
        "period": "2024-03",
        "object_code": "machine",
        "day": "2024-03-01 03:00:00",
        "loan": None
        if i % 17 == 0
        else str(i % 8192).zfill(7)
        if i % 11 == 0
        else str(i % 8192),
        "note": (
            "synthetic short device-note variation-"
            if i % 23
            else "synthetic longer device-note " + "h" * 52
        )
        + chr(65 + (i % 3)),
    }


def make(index):
    data = {
        "adapter": "field_pool",
        "engine": "elasticsearch",
        "es_index": index,
        "field_types": FIELDS,
        "required_fields": list(FIELDS),
    }
    intake = {
        "id": "intake",
        "module": "duplicate_groups",
        "duplicate_intake_audit": True,
        "duplicate_intake_month_field": "period",
        "province_field": "site",
        "record_field": "loan",
        "content_field": "note",
        "duplicate_intake_group_rows": True,
    }
    text = {
        "module": "duplicate_groups",
        "duplicate_key": "province_grid_raw",
        "duplicate_month_field": "period",
        "province_field": "site",
        "grid_field": "grid",
        "object_field": "object_code",
        "theme_field": "kind",
        "record_field": "loan",
        "content_field": "note",
        "time_field": "day",
    }
    joint = {
        **text,
        "id": "signals",
        "duplicate_theme_attribution": True,
        "duplicate_joint_review": True,
        "duplicate_joint_fragment": "variation",
        "duplicate_joint_short_max": 12,
        "duplicate_joint_public_regions": list(f"S{x}" for x in range(4)),
        "duplicate_joint_public_themes": list(str(x) for x in range(4)),
    }
    similar = {
        **text,
        "id": "similar",
        "duplicate_similar_summary": True,
        "duplicate_similar_budgeted": True,
        "duplicate_similar_spill": True,
        "duplicate_similar_summary_only": True,
        "duplicate_similar_method": "adjacent_edit_strict",
        "duplicate_similar_text_kib": 64,
        "duplicate_adjacent_min_chars": 10,
        "duplicate_adjacent_max_chars": 120,
        "similarity_threshold": 0.8,
        "top_size": 1,
    }
    aggregate = {
        "id": "facts",
        "module": "aggregate",
        "dimensions": [{"key": "site", "field": "site"}],
        "measures": [
            {"key": "n", "op": "count", "unit": "条"},
            {
                "key": "done",
                "op": "count",
                "unit": "条",
                "where": [{"field": "phase", "op": "eq", "value": "done"}],
            },
        ],
    }
    formula = {
        "id": "ratio",
        "module": "row_formula",
        "inputs": {"source": "facts"},
        "formula_result_rows": "items",
        "formula_result_grain": ["site"],
        "formula_bindings": ["a=done", "b=n"],
        "formula_expression": "a/b",
    }
    metrics = [
        {
            "id": f"duration_{i}",
            "module": "elapsed_duration_audit",
            "duration_start_field": "begin_at",
            "duration_end_field": "end_at",
            "duration_status_field": "phase",
            "duration_status_values": ["done"],
            "duration_limit_hours": 6,
            "duration_quality_axes": list(a),
        }
        for i, a in enumerate(NAMES)
    ]
    metrics.extend([intake, joint, similar, aggregate, formula])
    tables = [
        (
            f"时长{i}",
            f"duration_{i}",
            "quality_detail_rows",
            (
                "axis1",
                *(["axis2"] if len(a) > 1 else []),
                "count",
                "valid_duration",
                "overdue",
            ),
        )
        for i, a in enumerate(NAMES)
    ]
    tables.extend(
        [
            (
                "编号",
                "intake",
                "intake_summary_rows",
                (
                    "observed_rows",
                    "valid_id_rows",
                    "global_distinct_ids",
                    "global_id_excess",
                    "scan_state",
                    "id_coverage_state",
                ),
            ),
            (
                "同组信号",
                "signals",
                "exact_joint_province_rows",
                ("province", "observed", "eligible", "monthly_leave_one"),
            ),
            (
                "相似",
                "similar",
                "similar_dimension_rows",
                ("province", "theme", "month", "group_count", "candidate_pairs"),
            ),
            ("机构", "facts", "items", ("site", "n", "done")),
            ("公式", "ratio", "rows", ("site", "formula_value")),
        ]
    )
    blocks, ledgers = [], {}
    for i, (title, metric, rows, fields) in enumerate(tables):
        col = [{"key": x, "label": x} for x in fields]
        stop = {"metric": metric, "rows": rows, "columns": col}
        blocks.append({"type": "table", "title": title, **stop})
        ledgers[f"t{i}"] = {"metric": metric, "sheets": [{"sheet_name": title, **stop}]}
    return {
        "data": data,
        "metrics": {"metrics": metrics},
        "report": {
            "title": "公共合成设备日志",
            "chapters": [
                {
                    "id": "ch",
                    "number": 1,
                    "title": "核验",
                    "sections": [
                        {
                            "id": "s",
                            "title": "结果",
                            "renderer": "table_section",
                            "metrics": [m["id"] for m in metrics],
                        }
                    ],
                }
            ],
            "outputs": {"docx": [{"key": "evidence", "filename": "benchmark.docx"}]},
        },
        "narrative": {"chapters": {"ch": {"prompt_path": "model.txt", "fields": []}}},
        "render": {
            "content_templates": {"sections": {"s": {"blocks": blocks}}},
            "ledgers": ledgers,
        },
    }


def oracle(n, changed=False, hours=6):
    cols = ",".join(f"(i//{1 << j})%4 A{j}" for j in range(5))
    with duckdb.connect(":memory:", config={"threads": 1}) as db:
        db.execute(f"""CREATE VIEW v AS SELECT i%11 k, 'S' || i%4 site,{cols}, 'G' || CASE WHEN i%13=0 THEN i%19 ELSE 0 END grid,
   CASE WHEN i%23=0 THEN 'synthetic longer device-note ' || repeat('h',52) ELSE 'synthetic short device-note variation-' END
        || chr(CAST(65+i%3 AS INTEGER)) note,
   CASE WHEN i=16 AND {str(changed).upper()} THEN 3 ELSE i%11 END duration_case, CASE WHEN i%17=0 THEN NULL WHEN i%11=0 THEN lpad(CAST(i%8192 AS VARCHAR),7,'0') ELSE CAST(i%8192 AS VARCHAR) END loan FROM range({n}) t(i)""")
        group = db.execute(
            "SELECT site, count(*),count(*) FILTER(WHERE k<>4) FROM v GROUP BY site ORDER BY site"
        ).fetchall()
        intake = db.execute(
            "SELECT count(*),count(loan),count(distinct loan),count(loan)-count(distinct loan) FROM v"
        ).fetchone()
        duration = []
        for axes in NAMES:
            a = ",".join(f"A{AXES.index(key)}" for key in axes)
            records = db.execute(
                f"SELECT {a}, count(*),count(*) FILTER(WHERE duration_case>=3 AND k<>4),count(*) FILTER (WHERE duration_case>=5 AND {int(hours)}<8) FROM v GROUP BY {a} ORDER BY {a}"
            ).fetchall()
            duration.append([tuple(map(str, x)) for x in records])
        joint = db.execute("""SELECT site,sum(n),sum(n),sum(n-1) FROM
   (SELECT site,grid,note,count(*) n FROM v GROUP BY site,grid,note) GROUP BY site ORDER BY site""").fetchall()
        distinct = db.execute(
            "SELECT DISTINCT site, CAST(A2 AS VARCHAR), grid, note FROM v ORDER BY 1,2,3,4"
        ).fetchall()
    from itertools import groupby, pairwise

    similar = {}
    for (site, theme, grid), rows in groupby(distinct, key=lambda r: r[:3]):
        summary = similar.setdefault((site, theme), (0, 0))
        groups, pairs = summary
        active = False
        for a, b in pairwise([r[-1] for r in rows]):
            table = [[i + j for j in range(len(b) + 1)] for i in range(len(a) + 1)]
            for i in range(1, len(a) + 1):
                for j in range(1, len(b) + 1):
                    table[i][j] = min(
                        table[i - 1][j] + 1,
                        table[i][j - 1] + 1,
                        table[i - 1][j - 1] + (a[i - 1] != b[j - 1]),
                    )
            near = 1 - Fraction(table[-1][-1], max(len(a), len(b))) > Fraction(4, 5)
            groups += near and not active
            pairs += near
            active = near
        similar[site, theme] = (groups, pairs)
    return duration, tuple(map(str, intake)), group, joint, similar


def download(client, job, n):
    st = client.get(f"/api/reports/jobs/{job}").json()
    deadline = monotonic() + 3000
    while st["status"] in ("running", "queued") and monotonic() < deadline:
        sleep(5)
        st = client.get(f"/api/reports/jobs/{job}").json()
    assert st["status"] == "done", st.get("error") or st["status"]
    files = {}
    for f in st["outputs"]:
        suffix = Path(f["name"]).suffix
        if suffix in (".docx", ".xlsx"):
            response = client.get(
                f"/api/reports/jobs/{job}/files/{quote(f['name'], safe='')}"
            )
            assert response.is_success
            files[suffix] = response.content
    assert len(files) == 2
    return files


def prove(files, expected):
    durations, intake, facts, joint, similar = expected
    wb = load_workbook(io.BytesIO(files[".xlsx"]), data_only=True, read_only=True)
    doc = Document(io.BytesIO(files[".docx"]))
    word = [
        [tuple(x.text for x in r.cells) for r in table.rows] for table in doc.tables
    ]
    for i, rows in enumerate(durations):
        data = list(wb[f"时长{i}"].values)
        width = len(rows[0])
        header = tuple(f"axis{x + 1}" for x in range(width - 3)) + (
            "count",
            "valid_duration",
            "overdue",
        )
        j = next(j for j, r in enumerate(data) if tuple(r[:width]) == header)
        assert sorted(
            tuple(map(str, r[:width])) for r in data[j + 1 :] if r[0] is not None
        ) == sorted(rows)
        assert any(t[0] == header and sorted(t[1:]) == sorted(rows) for t in word)
    header = (
        "observed_rows",
        "valid_id_rows",
        "global_distinct_ids",
        "global_id_excess",
        "scan_state",
        "id_coverage_state",
    )
    data = list(wb["编号"].values)
    j = next(j for j, r in enumerate(data) if tuple(r[:6]) == header)
    want = (*intake, "complete", "partial")
    assert tuple(map(str, data[j + 1][:6])) == want and any(
        t[0] == header and t[1] == want for t in word
    )

    def extract(title, header):
        data = list(wb[title].values)
        j = next(j for j, row in enumerate(data) if tuple(row[: len(header)]) == header)
        return (
            tuple(row[: len(header)] for row in data[j + 1 :] if row[0] is not None),
            tuple(row for table in word if table[0] == header for row in table[1:]),
        )

    for title, header, wanted in [
        ("机构", ("site", "n", "done"), facts),
        ("同组信号", ("province", "observed", "eligible", "monthly_leave_one"), joint),
        (
            "相似",
            ("province", "theme", "month", "group_count", "candidate_pairs"),
            [(*key, *values) for key, values in similar.items()],
        ),
    ]:
        excel, docx = extract(title, header)
        for result in (excel, docx):
            projected = [r[:2] + r[3:] for r in result] if title == "相似" else result
            assert sorted(tuple(map(str, r)) for r in projected) == sorted(
                tuple(map(str, r)) for r in wanted
            ), (title, result, wanted)
    excel, docx = extract("公式", ("site", "formula_value"))
    for result in (excel, docx):
        assert [r[0] for r in sorted(result)] == [r[0] for r in facts]
        for row, (site, n, done) in zip(sorted(result), facts, strict=True):
            assert row[0] == site and isclose(
                float(row[-1]), done / n, abs_tol=0.006
            ), (row, done / n)
    wb.close()


def main():
    from terminator.agent_core import TerminatorAgent
    from terminator.api.profiles_io import write_profile
    from terminator.config.settings import get_settings

    url = os.environ["DAT_850_SYNTHETIC_ES_URL"]
    pw = os.environ["DAT_850_SYNTHETIC_ES_PASSWORD"]
    destination = urlsplit(url)
    assert (
        destination.scheme == "http"
        and destination.hostname == "127.0.0.1"
        and destination.port
        and not destination.username
    )
    os.environ.update(
        ES_URL=url,
        ES_USER="elastic",
        ES_PASSWORD=pw,
        LLM_BASE_URL="http://127.0.0.1:1/v1",
        LLM_MODEL="fixed-test-stub",
        LLM_API_KEY="synthetic",
        ENABLE_SCHEDULE="false",
        UPLOAD_REPORT_ENABLED="false",
        DAT_SIMILAR_MAX_SCAN_ROWS="5000000",
    )
    get_settings.cache_clear()
    phases = Counter()

    class Stub:
        is_available = True

        def chat(self, *a, **kw):
            start = monotonic()
            try:
                return "依据合成设备记录统计。"
            finally:
                phases["stub_calls"] += 1
                phases["stub_seconds"] += monotonic() - start

    TerminatorAgent.llm = Stub()
    api = import_module("terminator.api.app")
    with (
        TemporaryDirectory(prefix="p0-formal-", dir=sys.argv[1]) as directory,
        Elasticsearch(url, basic_auth=("elastic", pw), request_timeout=120) as es,
    ):
        root = Path(directory)
        n = int(sys.argv[2])
        index = f"dat-p0-test-{uuid4().hex}"
        assert 100 <= n <= get_settings().es_intake_scan_rows, (
            "row count exceeds the current deployment's exact-intake scan capacity"
        )
        reuse = "--reuse" in sys.argv
        ident = index.replace("-", "_")
        name, role, password = ident + "_reader", ident + "_role", uuid4().hex + "Aa1"
        api.REPO_ROOT = root
        api.PROFILES_DIR = root / "profiles"
        es.indices.create(
            index=index,
            settings={
                "number_of_shards": 1,
                "number_of_replicas": 0,
                "refresh_interval": "-1",
            },
            mappings={
                "properties": {
                    k: {"type": v, **({"index": False} if k == "note" else {})}
                    for k, v in FIELDS.items()
                }
            },
        )
        try:
            t = monotonic()
            ok, bad = helpers.bulk(
                es,
                ({"_index": index, "_id": str(i), "_source": row(i)} for i in range(n)),
                chunk_size=1800,
                max_chunk_bytes=4 * 1024**2,
            )
            assert ok == n and not bad
            es.indices.refresh(index=index)
            print("P0_INDEX_READY", n, monotonic() - t, flush=True)
            target = api.PROFILES_DIR / "p0_formal"
            target.mkdir(parents=True)
            parts = make(index)
            write_profile(target, parts)
            (target / "model.txt").write_text("只描述合成结果。")
            if reuse:
                es.security.put_role(
                    name=role,
                    cluster=["monitor"],
                    indices=[
                        {
                            "names": [index],
                            "privileges": ["read", "view_index_metadata", "monitor"],
                        }
                    ],
                )
                es.security.put_user(username=name, password=password, roles=[role])
                os.environ.update(ES_USER=name, ES_PASSWORD=password)
                get_settings.cache_clear()
            from terminator.data.es_snapshot import PointInTime

            original = PointInTime.pages
            page_counts = Counter()

            def pages(self, *args, **kwargs):
                page_counts["reads"] += 1
                for page in original(self, *args, **kwargs):
                    page_counts["pages"] += 1
                    page_counts["rows"] += len(page["hits"]["hits"])
                    yield page

            PointInTime.pages = pages

            def run(client, label, expected, reused=False):
                planned = None
                if reuse:
                    check = client.get(
                        f"/api/profiles/{target.name}/source-check?includeStats=true"
                    )
                    assert check.is_success, check.text
                    work = check.json()["generationWork"]
                    scan = [item for item in work if item["work"] == "scan"]
                    if reused:
                        assert (
                            len(work) == 17
                            and not scan
                            and all(item["work"] == "reuse" for item in work)
                        ), work
                    else:
                        planned = scan[0]["scanRounds"]
                        assert {item["scanRounds"] for item in scan} == {planned}
                        assert {item["scanRound"] for item in scan} == set(
                            range(1, planned + 1)
                        )
                page_counts.clear()
                prior = phases["stub_calls"]
                with probe(root) as usage:
                    response = client.post(
                        "/api/reports/run", json={"profile": target.name}
                    )
                    assert response.is_success, response.text
                    job = response.json()["jobId"]
                    print("P0_FORMAL_START", label, job, n, flush=True)
                    files = download(client, job, n)
                prove(files, expected)
                assert phases["stub_calls"] == prior + 1, phases
                if reused:
                    assert not page_counts, page_counts
                else:
                    assert page_counts["reads"] > 0, page_counts
                    if planned is not None:
                        assert page_counts["reads"] == planned, (page_counts, planned)
                print(
                    "P0_FORMAL_OK",
                    label,
                    n,
                    job,
                    usage,
                    phases,
                    page_counts,
                    flush=True,
                )

            with TestClient(api.create_app()) as client:
                run(client, "cold", oracle(n))
                if reuse:
                    title = "同一完整统计只改标题"
                    report = {**parts["report"], "title": title}
                    saved = client.put(
                        f"/api/profiles/{target.name}",
                        json={"parts": {"report": report}},
                    )
                    assert saved.is_success, saved.text
                    run(client, "style-only", oracle(n), reused=True)
                    es.update(
                        index=index,
                        id="16",
                        doc={"end_at": "2024-03-01 07:00:00"},
                        refresh=True,
                    )
                    run(client, "same-count-update", oracle(n, changed=True))
                    plus = n + 37
                    added, rejected = helpers.bulk(
                        es,
                        (
                            {"_index": index, "_id": str(i), "_source": row(i)}
                            for i in range(n, plus)
                        ),
                    )
                    assert added == 37 and not rejected
                    es.indices.refresh(index=index)
                    run(client, "append", oracle(plus, changed=True))
                    metrics = parts["metrics"]["metrics"]
                    metrics[0] = {**metrics[0], "duration_limit_hours": 8}
                    save = client.put(
                        f"/api/profiles/{target.name}",
                        json={"parts": {"metrics": {"metrics": metrics}}},
                    )
                    assert save.is_success, save.text
                    tuned = oracle(plus, changed=True)
                    tuned[0][0] = oracle(plus, changed=True, hours=8)[0][0]
                    run(client, "single-metric-threshold", tuned)
                    before_limit = set((root / "outputs").glob("report_*"))
                    old_limit = os.environ.get("ES_INTAKE_SCAN_ROWS")
                    os.environ["ES_INTAKE_SCAN_ROWS"] = str(n - 1)
                    get_settings.cache_clear()
                    try:
                        denied = client.post(
                            "/api/reports/run", json={"profile": target.name}
                        )
                        assert denied.is_success, denied.text
                        token = denied.json()["jobId"]
                        try:
                            download(client, token, n)
                        except AssertionError:
                            state = client.get(f"/api/reports/jobs/{token}").json()
                            assert (
                                state["status"] == "error"
                                and "超过本部署扫描预算" in state["error"]
                            ), state
                            assert not state.get("outputs") and before_limit == set(
                                (root / "outputs").glob("report_*")
                            )
                            print(
                                "P0_LIMIT_FAILED_WITHOUT_PUBLICATION", token, flush=True
                            )
                        else:
                            raise AssertionError(
                                "cached output bypassed the lowered deployment row allowance"
                            )
                    finally:
                        if old_limit is None:
                            os.environ.pop("ES_INTAKE_SCAN_ROWS", None)
                        else:
                            os.environ["ES_INTAKE_SCAN_ROWS"] = old_limit
                        get_settings.cache_clear()
                    from terminator.progress import PreviewCancelled

                    def cancel(stage, *detail):
                        if stage == "metrics" and "正在处理当前页" in detail[-1]:
                            raise PreviewCancelled("合成正式流水线：首个非空页取消")

                    # A new visible version ensures the cancellation exercises a real scan,
                    # not the verified warm statistics path.
                    es.update(
                        index=index,
                        id="16",
                        doc={"end_at": "2024-03-01 09:00:00"},
                        refresh=True,
                    )
                    before_cancel = root / "cancelled"
                    try:
                        TerminatorAgent().generate_report(
                            before_cancel,
                            profile_path=str(target),
                            on_progress=cancel,
                            checkpoint_for_render=True,
                        )
                    except PreviewCancelled:
                        assert not before_cancel.exists()
                        count = es.indices.stats(index=index, metric="search")[
                            "indices"
                        ][index]["total"]["search"]["open_contexts"]
                        assert (
                            count == 0
                            and not list(root.rglob("keys.sqlite3"))
                            and not list(root.rglob("ordered.sqlite"))
                        )
                        print("P0_CANCEL_CLOSED_PIT_AND_NO_FILES", flush=True)
                    else:
                        raise AssertionError(
                            "candidate cancel did not reach the intended stage"
                        )
                    before = set((root / "outputs").glob("report_*"))
                    es.security.disable_user(username=name)
                    reply = client.post(
                        "/api/reports/run", json={"profile": target.name}
                    )
                    if reply.is_success:
                        token = reply.json()["jobId"]
                        try:
                            download(client, token, n)
                        except AssertionError:
                            status = client.get(f"/api/reports/jobs/{token}").json()
                            assert status["status"] == "error" and not status.get(
                                "outputs"
                            ), status
                        else:
                            raise AssertionError("revoked index generated a report")
                    assert before == set((root / "outputs").glob("report_*"))
                    print("P0_REVOKED_NO_PUBLISH", reply.status_code, flush=True)
        finally:
            if reuse:
                es.security.delete_user(username=name)
                es.security.delete_role(name=role)
            es.indices.delete(index=index)


if __name__ == "__main__":
    main()
