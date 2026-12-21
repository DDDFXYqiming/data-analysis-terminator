"""Time exact same synthetic XLSX bytes through the official DAT import routes.

Usage: PYTHONPATH=src:. python scripts/benchmark_import_p0_850.py SCRATCH [ROWS]
--write-fixture writes the four source files and ZIP to SCRATCH, without ES.
Use --fixture DIR in multiple worktrees to reuse precisely those files.
Run only against a disposable loopback ES via DAT_850_SYNTHETIC_ES_URL and
DAT_850_SYNTHETIC_ES_PASSWORD. Each import uses a new private test index name.
"""

import argparse
import json
import os
import resource
from collections import Counter
from importlib import import_module
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter, process_time
from urllib.parse import urlsplit
from uuid import uuid4
from zipfile import ZIP_STORED, ZipFile

from elasticsearch import Elasticsearch
from fastapi.testclient import TestClient
from openpyxl import Workbook

FIELDS = {
    "code": "keyword",
    "note": "text",
    "at": "datetime",
    "finish": "datetime",
    "region": "keyword",
}
SENTINELS = ("NA", "NULL", "None", "N/A", "nan", "正常")


def fixture(root, n, write=False):
    files = [root / f"sample-{i}.xlsx" for i in range(4)]
    bundle = root / "sample.zip"
    if write:
        for i, item in enumerate(files):
            book = Workbook(write_only=True)
            sheet = book.create_sheet()
            sheet.append(list(FIELDS))
            for j in range(i * n // 4, (i + 1) * n // 4):
                sheet.append(
                    [
                        f"{j:09d}",
                        SENTINELS[j % len(SENTINELS)],
                        "2024-03-01 01:00:00",
                        "2024-03-01 09:00:00",
                        str(j % 8),
                    ]
                )
            book.save(item)
        with ZipFile(bundle, "w", ZIP_STORED) as zipped:
            for f in files:
                zipped.write(f, arcname=f.name)
    assert all(path.is_file() for path in (*files, bundle))
    return files, bundle


def measure(stats, name, callback, *args, **kwargs):
    time, cpu = perf_counter(), process_time()
    before = resource.getrusage(resource.RUSAGE_CHILDREN)
    result = callback(*args, **kwargs)
    after = resource.getrusage(resource.RUSAGE_CHILDREN)
    stats[name + "_wall_seconds"] += perf_counter() - time
    stats[name + "_parent_cpu_seconds"] += process_time() - cpu
    stats[name + "_child_cpu_seconds"] += (
        after.ru_utime + after.ru_stime - before.ru_utime - before.ru_stime
    )
    return result


def confirmed(client, profile, path, mode, stats):
    api = f"/api/profiles/{profile}/import"
    parsed_before_preview = stats["zip_parse_calls"]
    with path.open("rb") as handle:
        preview = measure(
            stats,
            "header",
            client.post,
            api + "/headers",
            files={"file": (path.name, handle)},
        )
    assert preview.is_success, preview.text
    body = preview.json()
    spec = {
        "kind": "import",
        "profile": profile,
        "requestId": uuid4().hex,
        "recreate": mode == "zip-token-rebuild",
        "appendByContent": mode != "zip-token-rebuild",
        "mapping": {field: field for field in FIELDS},
        **{key: body[key] for key in ("filename", "sha256", "revision")},
    }
    if path.suffix == ".zip":
        spec["archiveToken"] = body["archiveToken"]
        assert stats["zip_parse_calls"] == parsed_before_preview + 1
    review = measure(stats, "review", client.post, "/api/operations/review", json=spec)
    assert review.is_success, review.text
    ticket = review.json()
    assert ticket["status"] == "review", ticket
    form = {"request": json.dumps(spec), "proof": ticket["proof"]}
    url = f"/api/operations/{ticket['id']}/confirm"
    if "archiveToken" in spec:
        res = measure(stats, "confirm", client.post, url, data=form)
        stats["zip_confirm_rescans"] = stats["zip_parse_calls"] - parsed_before_preview - 1
        assert stats["zip_confirm_rescans"] == 0
    else:
        with path.open("rb") as handle:
            res = measure(
                stats,
                "confirm",
                client.post,
                url,
                data=form,
                files={"file": (path.name, handle)},
            )
    assert res.is_success, res.text
    operation = res.json()
    assert operation["status"] == "done", operation
    return operation["result"]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("scratch", type=Path)
    parser.add_argument("rows", nargs="?", type=int, default=60_000)
    parser.add_argument("--write-fixture", action="store_true")
    parser.add_argument("--fixture", type=Path)
    parser.add_argument(
        "--legacy-plain",
        action="store_true",
        help="on sources predating #877, allow legacy loss of plain XLSX sentinel strings only",
    )
    args = parser.parse_args()
    if not 100 <= args.rows <= 240_000:
        parser.error("synthetic intake fixture exceeds intended row budget")
    if args.write_fixture:
        args.scratch.mkdir(parents=True, exist_ok=False)
        fixture(args.scratch, args.rows, write=True)
        return

    from terminator.api.profiles_io import write_profile
    from terminator.config.settings import get_settings
    from terminator.data import excel_loader, importer
    from terminator.data.derived_fields import DerivedFields

    env = os.environ
    uri, password = (
        env["DAT_850_SYNTHETIC_ES_URL"],
        env["DAT_850_SYNTHETIC_ES_PASSWORD"],
    )
    endpoint = urlsplit(uri)
    assert (
        endpoint.scheme == "http"
        and endpoint.hostname == "127.0.0.1"
        and endpoint.port
        and not endpoint.username
    )
    env.update(
        ES_URL=uri,
        ES_USER="elastic",
        ES_PASSWORD=password,
        LLM_BASE_URL="",
        LLM_MODEL="",
        LLM_API_KEY="",
        ENABLE_SCHEDULE="false",
        UPLOAD_REPORT_ENABLED="false",
    )
    env.pop("ES_USERNAME", None)
    get_settings.cache_clear()
    app = import_module("terminator.api.app")
    stats = Counter()

    def timed(obj, name, label):
        orig = getattr(obj, name)

        def wrapped(*a, **kw):
            started = perf_counter()
            try:
                result = orig(*a, **kw)
                if label == "bulk":
                    stats["server_bulk_seconds"] += result.get("took", 0) / 1000
                return result
            finally:
                stats[label + "_calls"] += 1
                stats[label + "_seconds"] += perf_counter() - started

        setattr(obj, name, wrapped)

    for obj, name, label in (
        (app, "read_archive", "zip_parse"),
        (app.Archive, "write_parts", "zip_prepare"),
        (excel_loader, "read_sheet", "single_sheet_parse"),
        (DerivedFields, "apply", "parent_derivation"),
        (Elasticsearch, "bulk", "bulk"),
        (importer, "_replace", "verified_replace"),
    ):
        timed(obj, name, label)

    with (
        TemporaryDirectory(prefix="dat-p0-import-", dir=args.scratch) as folder,
        Elasticsearch(uri, basic_auth=("elastic", password)) as es,
    ):
        root = Path(folder)
        app.REPO_ROOT, app.PROFILES_DIR = root, root / "profiles"
        items, archive = fixture(
            args.fixture or root, args.rows, write=args.fixture is None
        )
        modes = {
            "files": items,
            "zip-token": [archive],
            "zip-direct": [archive],
            "zip-token-rebuild": [archive],
        }
        with TestClient(app.create_app()) as client:
            for mode, files in modes.items():
                index = f"dat-test-intake-{uuid4().hex}"
                target = app.PROFILES_DIR / mode
                target.mkdir(parents=True)
                write_profile(
                    target,
                    {
                        "data": {
                            "adapter": "excel",
                            "engine": "elasticsearch",
                            "es_index": index,
                            "required_fields": [k for k in FIELDS if k != "note"],
                            "field_types": FIELDS,
                            "derived_fields": {
                                "elapsed": {
                                    "op": "elapsed_hours",
                                    "source": "at",
                                    "end": "finish",
                                },
                                "late": {
                                    "op": "threshold",
                                    "source": "elapsed",
                                    "limit": 6,
                                },
                            },
                        },
                        "metrics": {"metrics": []},
                        "report": {"title": "合成设备导入", "chapters": []},
                    },
                )
                try:
                    stats.clear()
                    results = []
                    for f in files:
                        if mode == "zip-direct":
                            with f.open("rb") as handle:
                                res = measure(
                                    stats,
                                    "direct",
                                    client.post,
                                    f"/api/profiles/{target.name}/import?append_by_content=true",
                                    files={"file": (f.name, handle)},
                                )
                            assert res.is_success, res.text
                            receipt = res.json()
                        else:
                            receipt = confirmed(client, target.name, f, mode, stats)
                        results.append(
                            (receipt["total"], receipt["success"], receipt["failed"])
                        )
                    assert (
                        sum(r[0] for r in results)
                        == sum(r[1] for r in results)
                        == args.rows
                    )
                    assert not any(r[2] for r in results)
                    assert stats["zip_parse_calls"] == (mode != "files"), stats
                    assert es.count(index=index)["count"] == args.rows
                    records = es.search(
                        index=index,
                        query={"terms": {"code": [f"{i:09d}" for i in range(6)]}},
                        size=6,
                    )["hits"]["hits"]
                    sources = sorted(
                        [entry["_source"] for entry in records],
                        key=lambda row: row["code"],
                    )
                    assert [r["code"] for r in sources] == [
                        f"{i:09d}" for i in range(6)
                    ]
                    notes = tuple(row.get("note") for row in sources)
                    if mode != "files" or not args.legacy_plain:
                        assert notes == SENTINELS, notes
                    else:
                        assert notes[-1] == SENTINELS[-1]
                    assert [(r["elapsed"], r["late"]) for r in sources] == [
                        (8.0, 1)
                    ] * 6
                    print(
                        "P0_CAUSAL_IMPORT",
                        mode,
                        args.rows,
                        results,
                        notes,
                        {key: round(value, 3) for key, value in stats.items()},
                        flush=True,
                    )
                finally:
                    es.indices.delete(index=index, ignore_unavailable=True)


if __name__ == "__main__":
    main()
