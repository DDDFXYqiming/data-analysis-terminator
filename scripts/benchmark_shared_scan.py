"""Linux/DuckDB public synthetic benchmark for mixed record collectors (#850)."""
from __future__ import annotations

import argparse
from collections import Counter
from contextlib import ExitStack
import json
import os
from pathlib import Path
import sys
import tempfile
import time
from unittest.mock import patch

from terminator.agent_core import TerminatorAgent
from terminator.analysis.metrics import execution
from terminator.analysis.metrics.standalone import duplicate_exact, elapsed_duration_audit
from terminator.analysis.portable import runtime
from terminator.api.profiles_io import write_profile
from terminator.data import dataset


SCHEMA = dict(rid="keyword", period="keyword", region="keyword", grid="keyword", message="keyword",
              theme="keyword", obj="keyword", start="keyword", end="keyword")
SCAN_COLUMNS = [{"key": "count", "label": "记录"}]


def rows(n, keys, width, skew, *, offset=0):
    """Whitespace-only text differences must remain separate exact keys."""
    for i in range(offset, offset + n):
        k = 0 if i * 37 % 100 < skew else 1 + (i * 1237) % keys
        text = f"合成{k:06d}" + (" " if i % 3 else "  ") + "a" * width
        yield dict(rid=str(i), period=f"2026-0{1 + i % 2}", region="西" if k % 2 else "东",
                   grid=f"网格{k%11}", message=text, theme="", obj="",
                   start="20260101000000", end="20260101020000" if i % 2 else "20260101040000")


def settings(root):
    profile = root / "profiles" / "synthetic-scan"
    profile.mkdir(parents=True)
    data = {"engine": "duckdb", "dataset_id": dataset.new_id(), "field_types": SCHEMA}
    duration = {"module": "elapsed_duration_audit", "duration_start_field": "start", "duration_end_field": "end",
                "duration_month_field": "period", "duration_region_field": "region", "duration_limit_hours": 3}
    repeats = {"module": "duplicate_groups", "duplicate_key": "province_grid_raw",
               "content_field": "message", "province_field": "region", "grid_field": "grid", "theme_field": "theme",
               "object_field": "obj", "time_field": "start", "record_field": "rid", "duplicate_month_field": "period",
               "similar_limit": 0, "top_size": 20}
    metrics = {"metrics": [
        {**duration, "id": "duration_region", "duration_quality_axes": ["region"]},
        {**duration, "id": "duration_month", "duration_quality_axes": ["@month"]},
        {**repeats, "id": "exact_whole"}, {**repeats, "id": "exact_month", "duplicate_window": "per_month"},
    ]}
    report = {"title": "合成共享扫描", "outputs": {"docx": [{"key": "summary", "filename": "合成摘要.docx"}]},
              "chapters": [{"id": "ch", "number": 1, "title": "统计", "sections": [
                  {"id": "s", "title": "合成核验", "renderer": "table_section",
                   "metrics": [metric["id"] for metric in metrics["metrics"]]},
              ]}]}
    render = {
        "content_templates": {"sections": {"s": {"blocks": [
            {"type": "table", "metric": "duration_region", "rows": "quality_summary_rows", "columns": SCAN_COLUMNS},
        ]}}},
        "ledgers": {"duration": {"metric": "duration_region", "sheets": [
            {"sheet_name": "扫描", "rows": "quality_summary_rows", "columns": SCAN_COLUMNS},
        ]}},
    }
    write_profile(profile, {"data": data, "metrics": metrics, "report": report, "render": render})
    return profile, data, metrics, render


def independent(items, threshold):
    whole = Counter((row["region"], row["grid"], row["message"]) for row in items)
    monthly = Counter((row["region"], row["period"], row["grid"], row["message"]) for row in items)

    def exact(counts):
        repeated = [count for count in counts.values() if count >= 2]
        return [len(repeated), sum(repeated), sum(count - 1 for count in repeated)]

    return {"rows": len(items), "overdue": sum(int(row["end"][8:10]) > threshold for row in items),
            "whole": exact(whole), "monthly": exact(monthly)}


def verify(results, expected):
    actual = {}
    for mid in ("duration_region", "duration_month"):
        [summary] = results[mid]["quality_summary_rows"]
        actual[mid] = [summary["count"], summary["overdue"]]
        assert actual[mid] == [expected["rows"], expected["overdue"]], (mid, actual, expected)
    for mid, field in (("exact_whole", "whole"), ("exact_month", "monthly")):
        exact = results[mid]["exact_totals"]
        actual[mid] = [exact[k] for k in ("groups", "involved_rows", "leave_one_excess")]
        assert actual[mid] == expected[field] and exact["all_rows"] == expected["rows"], (mid, actual, expected)
    return actual


def temporary_blocks(directory):
    # Only this process's dedicated scratch directory. Linux can expose
    # anonymous temporary files as an unlinked descriptor without an
    # SQLite-specific name.
    total = 0
    for fd in Path("/proc/self/fd").iterdir():
        try:
            name = os.readlink(fd).removesuffix(" (deleted)")
            if Path(name).parent == directory:
                total += fd.stat().st_blocks * 512
        except FileNotFoundError:
            pass
    return total


def measure(action, share, scratch):
    import resource

    stats = dict(scans=0, pages=0, source_rows=0, timestamp_parses=0, exact_insert_seconds=0.,
                 exact_merge_seconds=0., exact_primary_pages_bytes=0, exact_sampled_disk_bytes=0,
                 exact_merge_temp_btrees=0)
    scratch = scratch.resolve()
    original_read = runtime.record_pages
    original_time = elapsed_duration_audit._time
    original_add = duplicate_exact.ExactRows.add_page
    original_finish = duplicate_exact.ExactRows.finish

    def read(*args):
        stats["scans"] += 1
        for page in original_read(*args):
            stats["pages"] += 1
            stats["source_rows"] += len(page["hits"]["hits"])
            yield page

    def parse(*args):
        stats["timestamp_parses"] += 1
        return original_time(*args)

    def add(store, page):
        start = time.perf_counter()
        original_add(store, page)
        stats["exact_insert_seconds"] += time.perf_counter() - start
        # Logical index allocation and physical spill are different: SQLite
        # can keep small anonymous scratch data in its private cache.
        stats["exact_sampled_disk_bytes"] = max(stats["exact_sampled_disk_bytes"], temporary_blocks(scratch))

    def finish(store, *args):
        pages = store.db.execute("PRAGMA page_count").fetchone()[0]
        size = store.db.execute("PRAGMA page_size").fetchone()[0]
        stats["exact_primary_pages_bytes"] += pages * size
        plan = store.db.execute(
            "EXPLAIN QUERY PLAN SELECT * FROM scan ORDER BY province_key, month, grid, content, seq").fetchall()
        stats["exact_merge_temp_btrees"] += sum("USE TEMP B-TREE" in item[-1] for item in plan)
        start = time.perf_counter()
        output = original_finish(store, *args)
        stats["exact_merge_seconds"] += time.perf_counter() - start
        return output

    with ExitStack() as changes:
        changes.enter_context(patch.dict(os.environ, {"SQLITE_TMPDIR": str(scratch)}))
        changes.enter_context(patch.object(runtime, "record_pages", read))
        changes.enter_context(patch.object(elapsed_duration_audit, "_time", parse))
        changes.enter_context(patch.object(duplicate_exact.ExactRows, "add_page", add))
        changes.enter_context(patch.object(duplicate_exact.ExactRows, "finish", finish))
        if not share:
            changes.enter_context(patch.object(execution, "_scan_groups", lambda _, **_options: {}))
        wall, cpu = time.perf_counter(), time.process_time()
        result = action()
        stats["elapsed_s"] = round(time.perf_counter() - wall, 4)
        stats["cpu_s"] = round(time.process_time() - cpu, 4)
    stats["peak_process_rss_kib"] = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    return result, stats


def exercise(root, *, n, keys, width, skew, share):
    profile, data, metrics, render = settings(root)
    scratch = root / "sqlite-scratch"
    scratch.mkdir()
    records = list(rows(n, keys, width, skew))
    dataset.publish_rows(profile, data, SCHEMA, lambda: (len(records), iter(records)), replace=True)
    stages = {}
    threshold = 3
    for stage in ("cold", "style_only", "changed_rule", "append"):
        if stage == "style_only":
            render["theme"] = {"primary_color": "#2964a0"}
            write_profile(profile, {"render": render})
        elif stage == "changed_rule":
            threshold = 1
            for metric in metrics["metrics"][:2]:
                metric["duration_limit_hours"] = threshold
            write_profile(profile, {"metrics": metrics})
        elif stage == "append":
            appended = list(rows(max(2, n//8), keys, width, skew, offset=n))
            dataset.publish_rows(profile, data, SCHEMA, lambda: (len(appended), iter(appended)), replace=False)
            records.extend(appended)
        result, stats = measure(lambda: TerminatorAgent().analyze(
            profile_path=str(profile), checkpoint_for_render=True), share, scratch)
        stats["verified"] = verify(result.metric_results, independent(records, threshold))
        assert stats["scans"] == (0 if stage == "style_only" else 1 if share else 4), (stage, stats)
        assert stats["source_rows"] == (len(records) * stats["scans"]), (stage, stats)
        assert stats["timestamp_parses"] == (0 if stage == "style_only" else len(records) * (2 if share else 4)), (stage, stats)
        stages[stage] = stats
    return stages


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--rows", type=int, default=4000)
    parser.add_argument("--keys", type=int, default=400)
    parser.add_argument("--text-length", type=int, default=180, help="suffix bytes per synthetic text")
    parser.add_argument("--skew", type=int, default=55, help="percentage assigned the same hot key")
    parser.add_argument("--mode", required=True, choices=("independent", "shared"))
    options = parser.parse_args()
    if not sys.platform.startswith("linux"):
        parser.error("this resource benchmark requires Linux")
    if (not 8 <= options.rows <= 1_000_000 or not 1 <= options.keys <= 1_000_000
            or not 0 <= options.text_length <= 4000 or not 0 <= options.skew <= 99):
        parser.error("invalid synthetic benchmark dimensions")
    with tempfile.TemporaryDirectory(prefix="dat-public-scan-") as temp:
        stages = exercise(Path(temp), n=options.rows, keys=options.keys, width=options.text_length,
                          skew=options.skew, share=options.mode == "shared")
    print(json.dumps({"input": vars(options), "stages": stages}, ensure_ascii=False, sort_keys=True))


if __name__ == "__main__":
    main()
