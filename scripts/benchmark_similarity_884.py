"""Create, import, run and independently verify the public #884 synthetic Profile.

PYTHONPATH=src:. python scripts/benchmark_similarity_884.py /path/to/new-output-dir
No external source or model. Saves the importable Profile ZIP, CSV, and the
bounded/increased-budget formal Word and Excel files under that directory.
"""

from __future__ import annotations

import csv
import io
import json
import os
import sys
from importlib import import_module
from itertools import pairwise
from pathlib import Path
from time import monotonic, sleep
from urllib.parse import quote
from zipfile import ZIP_DEFLATED, ZipFile

import duckdb
from docx import Document
from fastapi.testclient import TestClient
from openpyxl import load_workbook

from terminator.analysis.metrics.result_contract import composition_fields, describe

N = 160_000
FIELDS = dict(
    record_id="keyword",
    period="keyword",
    day="date",
    region="keyword",
    grid="keyword",
    theme="keyword",
    content="text",
)
SUMMARY = (
    "distance_unit",
    "denominator_unit",
    "work_requested",
    "work_limit",
    "status",
    "observed",
    "scope_eligible",
    "scope_excluded",
    "exact_copies",
    "uncomputed_texts",
    "candidate_pairs",
    "work_units",
    "short_content",
    "long_content",
    "missing_key",
)
DIM = (
    "province",
    "theme",
    "group_count",
    "involved_count",
    "leave_one_excess",
    "candidate_pairs",
    "max_similarity",
)
PART = ("province", "grid", "theme", "status", "candidate_pairs", "max_similarity")
EXACT = ("all_rows", "groups", "involved_rows", "leave_one_excess")


def fixture(path):
    with path.open("w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(FIELDS)

        def add(n, r, g, t, s):
            w.writerow((f"SYNTH-{n:06d}", "2026-02", "2026-02-05", r, g, t, s))

        for i in range(N):
            g = i % 8
            add(i, f"R{g % 2}", f"HIDDEN-{g}", f"fleet_{(g // 2) % 2}", "A" * 90 + f"{i:06d}")
        add(N, "R0", "HIDDEN-0", "fleet_0", "A" * 90 + "000000")
        for j, (a, b) in enumerate(
            (
                ("AAAAAAAAAAA甲", "AAAAAAAAAAA乙"),
                ("AAAAAAAAAAA1", "AAAAAAAAAAA2"),
                ("AAAAAAAAAAA🙂", "AAAAAAAAAAA🙃"),
            )
        ):
            add(N + 1 + j * 2, "R0", f"HIDDEN-U{j}", "unicode", a)
            add(N + 2 + j * 2, "R0", f"HIDDEN-U{j}", "unicode", b)
        for j, t in enumerate(("unknown", "pending")):
            for k in range(2):
                add(N + 7 + j * 2 + k, "R1", f"HIDDEN-X{j}", t, "Excluded duplicate synthetic note")


def profile():
    base = {
        "module": "duplicate_groups",
        "province_field": "region",
        "grid_field": "grid",
        "theme_field": "theme",
        "content_field": "content",
        "record_field": "record_id",
        "duplicate_month_field": "period",
    }
    review = {
        **base,
        "duplicate_similar_summary": True,
        "duplicate_similar_budgeted": True,
        "duplicate_similar_spill": True,
        "duplicate_similar_summary_only": True,
        "duplicate_similar_method": "adjacent_edit_strict",
        "duplicate_adjacent_max_chars": 96,
        "top_size": 1,
    }
    native = {"id": "chars", **review, "duplicate_similar_include_labels": ["unicode"]}
    legacy = {
        "id": "legacy",
        **review,
        "duplicate_similar_include_labels": ["unicode"],
        "duplicate_similar_distance": "utf8_bytes_with_character_denominator",
    }
    big = {
        "id": "large",
        **review,
        "duplicate_similar_include_labels": ["fleet_0", "fleet_1"],
        "duplicate_similar_exclude_labels": ["unknown", "pending"],
        "duplicate_similar_work_limit": 1_600_000_000,
    }
    exact = {"id": "exact", **base, "duplicate_exact_diagnostics": True, "duplicate_key": "province_grid_raw"}
    raw = {
        "id": "all_categories",
        "module": "aggregate",
        "dimensions": [{"key": "theme", "field": "theme"}],
        "measures": [{"key": "n", "op": "count", "unit": "条"}],
    }
    schema = composition_fields(describe("duplicate_groups", big), "similar_dimension_rows")
    chosen = ("province", "theme", "month", "window", "candidate_pairs", "max_similarity")
    combine = {
        "id": "parent",
        "module": "result_projection",
        "inputs": {"source": "large"},
        "row_set": "similar_dimension_rows",
        "projection_columns": [{"key": k, **schema[k]} for k in chosen],
        "projection_rollup": json.dumps(
            {"group_by": ["province"], "measures": {"candidate_pairs": "sum", "max_similarity": "max"}}
        ),
    }
    metrics = [native, legacy, big, exact, raw, combine]
    tables = [
        ("字符核对", "chars", "similar_review_summary", SUMMARY),
        ("字节兼容", "legacy", "similar_review_summary", SUMMARY),
        ("比较预算", "large", "similar_review_summary", SUMMARY),
        ("分区", "large", "similar_partition_rows", PART),
        ("完整地区主题", "large", "similar_dimension_rows", DIM),
        ("父层合计", "parent", "rows", ("province", "candidate_pairs", "max_similarity")),
        ("全范围", "all_categories", "items", ("theme", "n")),
        ("原文精确", "exact", "exact_diagnostic_summary", EXACT),
    ]
    blocks, ledgers = [], {}
    for i, (name, mid, rows, keys) in enumerate(tables):
        table = {"metric": mid, "rows": rows, "columns": [{"key": k, "label": k} for k in keys]}
        blocks.append({"type": "table", "title": name, **table})
        ledgers[f"sheet{i}"] = {"metric": mid, "sheets": [{"sheet_name": name, **table}]}
    cfg = {
        "data": {
            "engine": "duckdb",
            "adapter": "field_pool",
            "date_field": "day",
            "month_field": "period",
            "field_types": FIELDS,
            "required_fields": list(FIELDS),
            "identity_fields": ["record_id"],
        },
        "metrics": {"metrics": metrics},
        "report": {
            "title": "公开设备相似核对",
            "heading_titles": "plain-v1",
            "chapters": [
                {
                    "id": "c",
                    "number": 1,
                    "title": "设备",
                    "sections": [
                        {
                            "id": "s",
                            "title": "核验",
                            "renderer": "table_section",
                            "metrics": [m["id"] for m in metrics],
                        }
                    ],
                }
            ],
            "outputs": {"docx": [{"key": "word", "filename": "similar-884.docx"}]},
        },
        "render": {
            "ledger_filename": "similar-884.xlsx",
            "content_templates": {"sections": {"s": {"blocks": blocks}}},
            "ledgers": ledgers,
        },
    }
    return cfg, tables


def char_score(a, b):
    dp = [[i + j for j in range(len(b) + 1)] for i in range(len(a) + 1)]
    for i in range(1, len(a) + 1):
        for j in range(1, len(b) + 1):
            dp[i][j] = min(dp[i - 1][j] + 1, dp[i][j - 1] + 1, dp[i - 1][j - 1] + (a[i - 1] != b[j - 1]))
    return 1 - dp[-1][-1] / max(len(a), len(b))


def oracle(path):
    with duckdb.connect(":memory:", config={"threads": 1}) as db:
        db.execute("create table source as select * from read_csv_auto(?, all_varchar=true)", [str(path)])
        partition = """
            with distincts as (select distinct region,grid,theme,content from source where starts_with(theme,'fleet_')),
            ordered as (select *, lag(content) over(partition by region,grid,theme order by content) as prev from distincts),
            scores as (select *, 1.0-levenshtein(content,prev)/greatest(length(content),length(prev)) as score from ordered)
        """
        groups = db.execute(
            partition
            + """
           select region,grid,theme,count(*),count(*) filter(where score>.9),max(score) filter(where score>.9)
           from scores group by all order by region,grid,theme
        """
        ).fetchall()
        assert len(groups) == 8 and sum(x[4] for x in groups) == N - 8
        unicode = db.execute(
            "select grid, list(content order by content) from source where theme='unicode' group by grid"
        ).fetchall()
        byte_hits = sum(
            db.execute(
                "select 1.0-levenshtein(?,?)/greatest(length(?),length(?))>.9", [a, b, a, b]
            ).fetchone()[0]
            for _, texts in unicode
            for a, b in pairwise(texts)
        )
        char_hits = sum(char_score(a, b) > 0.9 for _, texts in unicode for a, b in pairwise(texts))
        exact = db.execute(
            "select count(*),sum(n),sum(n-1) from (select count(*) n from source group by region,grid,content having count(*)>1)"
        ).fetchone()
        all_rows = db.execute("select theme,count(*) from source group by theme order by theme").fetchall()
    return groups, char_hits, byte_hits, exact, all_rows


def artifacts(client, name, directory, label):
    response = client.post("/api/reports/run", json={"profile": name})
    assert response.is_success, response.text
    job = response.json()["jobId"]
    at = monotonic()
    while True:
        state = client.get(f"/api/reports/jobs/{job}").json()
        if state["status"] not in ("queued", "running") or monotonic() - at > 360:
            break
        sleep(0.6)
    assert state["status"] == "done", state
    result = {}
    for f in state["outputs"]:
        suffix = Path(f["name"]).suffix
        if suffix in (".docx", ".xlsx"):
            out = client.get(f"/api/reports/jobs/{job}/files/{quote(f['name'], safe='')}")
            assert out.is_success, out.text
            result[suffix] = out.content
            (directory / (label + suffix)).write_bytes(out.content)
    assert set(result) == {".docx", ".xlsx"}
    print("884_FORMAL", label, job, round(monotonic() - at, 3), flush=True)
    return result


def verify(products, tables, answer, high):
    groups, chars, byte, exact, each = answer
    book = load_workbook(io.BytesIO(products[".xlsx"]), data_only=True, read_only=True)
    word = [
        [tuple(cell.text for cell in row.cells) for row in table.rows]
        for table in Document(io.BytesIO(products[".docx"])).tables
    ]

    def cells(name):
        header = next(keys for sheet, _, _, keys in tables if sheet == name)
        grid = list(book[name].values)
        pos = next((i for i, row in enumerate(grid) if row[: len(header)] == header), None)
        return [] if pos is None else [row[: len(header)] for row in grid[pos + 1 :] if row[0] is not None]

    assert cells("全范围") == each
    assert cells("原文精确") == [(N + 11, *exact)]
    assert cells("字符核对")[0][10] == chars and cells("字节兼容")[0][10] == byte
    assert cells("字节兼容")[0][:2] == ("utf8_bytes", "unicode_codepoints")
    assert (chars, byte) == (3, 2)
    (meta,) = cells("比较预算")
    assert meta[:9] == (
        "unicode_codepoints",
        "unicode_codepoints",
        1_600_000_000,
        1_600_000_000 if high else 1_000_000_000,
        "ok" if high else "partial",
        N + 11,
        N + 1,
        10,
        1,
    )
    theoretical = (N - 8) * (1 + 96 * 96)
    assert meta[11] == (theoretical if high else (1_000_000_000 // 9217) * 9217)
    assert meta[12:] == (0, 0, 0)
    word_audits = [table[1] for table in word if len(table) == 2 and table[0] == SUMMARY]
    assert word_audits == [tuple(map(str, cells(name)[0])) for name in ("字符核对", "字节兼容", "比较预算")]
    assert [table[1:] for table in word if table[0] == ("theme", "n")] == [[tuple(map(str, x)) for x in each]]
    assert [table[1:] for table in word if table[0] == EXACT] == [[tuple(map(str, (N + 11, *exact)))]]
    partition = cells("分区")
    assert len(partition) == 8
    if high:
        assert (meta[9], meta[10]) == (0, N - 8)
        for i, (r, _, t, count, pairs, max_similarity) in enumerate(groups, 1):
            got = partition[i - 1]
            assert got[:5] == (r, f"未公开组 {i:03d}", t, "ok", pairs)
            assert abs(got[5] - max_similarity) < 1e-12
        parent = {}
        for region, _, _, _, pairs, ceiling in groups:
            old, maxv = parent.get(region, (0, 0))
            parent[region] = (old + pairs, max(maxv, ceiling))
        for region, n, maxv in cells("父层合计"):
            assert isinstance(n, int) and parent[region][0] == n and abs(maxv - parent[region][1]) < 1e-12
        children = {}
        for region, _, theme, count, pairs, score in groups:
            cur = children.setdefault((region, theme), [0, 0, 0, 0])
            cur[0] += 1
            cur[1] += count
            cur[2] += pairs
            cur[3] += pairs
        assert {r[:2]: list(r[2:6]) for r in cells("完整地区主题")} == children
    else:
        assert meta[9] > 0 and 0 < meta[10] < N - 8
        assert any(r[3] == "partial" and r[4] in (None, "—") and r[5] in (None, "—") for r in partition)
        assert cells("父层合计") == cells("完整地区主题") == []
    expected_header = ("province", "candidate_pairs", "max_similarity")
    word_parent = [table for table in word if table[0] == expected_header]
    if high:
        assert len(word_parent) == 1 and len(word_parent[0]) == 3
        for region, n, x in word_parent[0][1:]:
            assert (
                int(n.replace(",", "")) == parent[region][0] and abs(float(x) - parent[region][1]) <= 0.0051
            )
    else:
        assert not word_parent or len(word_parent[0]) == 1
    assert "HIDDEN-" not in str(word) and "SYNTH-" not in str(word)
    assert "HIDDEN-" not in str([cells(k[0]) for k in tables])
    book.close()
    print("884_ORACLE", high, meta, "parent", parent if high else {}, flush=True)


def main():
    root = Path(sys.argv[1]).resolve()
    root.mkdir(parents=True)
    csv_path = root / "public-device-fixture.csv"
    fixture(csv_path)
    cfg, tables = profile()
    package = root / "similar-884-profile.zip"
    with ZipFile(package, "w", ZIP_DEFLATED) as z:
        for key, value in cfg.items():
            z.writestr(key + ".json", json.dumps(value, ensure_ascii=False))
    expected = oracle(csv_path)
    os.environ.update(
        ENABLE_SCHEDULE="false", UPLOAD_REPORT_ENABLED="false", DAT_SIMILAR_MAX_WORK_UNITS="1000000000"
    )
    api = import_module("terminator.api.app")
    api.PROFILES_DIR = root / "profiles"
    api.REPO_ROOT = root
    with TestClient(api.create_app()) as client:
        upload = {"files": (package.name, package.read_bytes())}
        pre = client.post(
            "/api/profile-import/check", files=upload, data={"name": "synthetic_similarity_884"}
        )
        assert pre.is_success and not [x for x in pre.json()["findings"] if x["level"] == "error"], pre.text
        checked = pre.json()
        r = client.post(
            "/api/profile-import/commit",
            files=upload,
            data={
                "name": checked["requestedName"],
                "checked_name": checked["name"],
                "digest": checked["digest"],
                "reviewed_source": "true",
            },
        )
        assert r.is_success, r.text
        name = r.json()["name"]
        with csv_path.open("rb") as f:
            imported = client.post(f"/api/profiles/{name}/import", files={"file": (csv_path.name, f)})
        assert imported.is_success, imported.text
        assert imported.json()["dataset"]["rowCount"] == N + 11, imported.text
        verify(artifacts(client, name, root, "bounded"), tables, expected, False)
        os.environ["DAT_SIMILAR_MAX_WORK_UNITS"] = "1600000000"
        verify(artifacts(client, name, root, "complete"), tables, expected, True)

        def metric_preview(allowance, status):
            os.environ["DAT_SIMILAR_MAX_WORK_UNITS"] = str(allowance)
            preview = client.post(
                "/api/metrics/preview", json={"profile": name, "metric": cfg["metrics"]["metrics"][2]}
            )
            assert preview.is_success and not preview.json()["mock"], preview.text
            data = preview.json()["data"]
            result = data["similar_review"]
            assert len(data["similar_pair_samples"]) == 1 and result["display_omitted"] > 0
            assert (result["status"], result["work_limit"]) == (status, allowance)
            print("884_PREVIEW", status, result["work_limit"], flush=True)

        # Change only the deployment allowance after a complete preview and report.
        metric_preview(1_600_000_000, "ok")
        metric_preview(1_000_000_000, "partial")
        verify(artifacts(client, name, root, "reduced"), tables, expected, False)
        metric_preview(1_600_000_000, "ok")


if __name__ == "__main__":
    main()
