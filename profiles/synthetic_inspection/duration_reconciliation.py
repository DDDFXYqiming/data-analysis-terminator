"""Add the #857 duration tie-outs to the shared inspection recipe or emit its 8+1 case."""
from __future__ import annotations

import argparse
from pathlib import Path

import seed


METRIC = "inspection_duration_tieout"
CONTROL = "inspection_total"
QUALITY = "quality_detail_rows"
BINS = "duration_distribution_rows"
QUALITY_TITLE = "站点时长质量"
BINS_TITLE = "记录时长分箱"
QUALITY_CHECK = "站点记录数之和"
BINS_CHECK = "全部档位的记录数之和"
CASES = (("A", "done", 0), ("A", "done", 2), ("A", "done", 3), ("A", "done", None),
         ("B", "done", 6), ("B", "done", 8), ("B", "done", -1), ("B", "open", 1))


def fixture_records(cases, *, start=1):
    for i, (site, state, hours) in enumerate(cases, start):
        end = "" if hours is None else (f"2025-02-28T{24 + hours:02}:00:00Z" if hours < 0
                                          else f"2025-03-01T{hours:02}:00:00Z")
        yield (f"D{i:02}", f"DI{i:02}", site, "Pump", "01", "Duration", "2025-03", "2025-03-01",
               "2025-03-01T00:00:00Z", end, state, 0, 0, "no", "", "false", "false")


def extend(parts, *, status="complete"):
    """Add disjoint IDs to an inspection Profile without altering old definitions."""
    parts["metrics"]["metrics"].append({
        "id": METRIC, "title": "完整读取后的时长勾稽", "module": "elapsed_duration_audit",
        "duration_start_field": "opened_at", "duration_end_field": "closed_at",
        "duration_status_field": "status", "duration_status_values": [status],
        "duration_timezone": "UTC", "duration_quality_axes": ["site"], "duration_distribution_edges": ["2", "6"],
    })
    sheets = []
    for title, rows, rule, keys in (
        (QUALITY_TITLE, QUALITY, QUALITY_CHECK, [("axis1", "站点"), ("count", "记录数"), ("valid_duration", "有效时长")]),
        (BINS_TITLE, BINS, BINS_CHECK, [("bucket", "档位"), ("count", "记录数"), ("bucket_order", "档位序号"), ("kind", "类型"),
                                      ("total_denominator", "原始分母"), ("valid_denominator", "有效分母"),
                                      ("all_pct", "占原始量比例"), ("valid_pct", "占有效量比例")]),
    ):
        sheets.append({
            "sheet_name": title, "rows": rows, "limit_unbounded": True,
            "columns": [{"key": k, "label": label} for k, label in keys],
            "reconciliation": [{"label": rule, "control": {"kind": "metric", "metric": CONTROL},
                                "actual": {"kind": "sum", "column": "count"}}],
        })
    parts["render"]["ledgers"][METRIC] = {"metric": METRIC, "sheets": sheets}


def focused():
    source = Path(__file__).resolve().parent
    data = seed.yaml_part(source / "data.yaml")
    data["timezone"] = "UTC"
    parts = {
        "data": data,
        "metrics": {"metrics": [
            next(m for m in seed.yaml_part(source / "metrics.yaml")["metrics"] if m["id"] == CONTROL)
        ]},
        "render": {"ledger_directory": True, "ledgers": {}},
        "report": {"title": "虚构巡检时长勾稽", "chapters": [{"id": "inspection", "title": "巡检",
                    "sections": [{"id": "overview", "title": "站点用时", "renderer": "table_section",
                                  "metrics": [METRIC]}]}],
                   "outputs": {"markdown": [{"key": "summary", "filename": "duration.md"}]}},
    }
    parts["render"]["content_templates"] = {"sections": {"overview": {"blocks": [{
        "type": "table", "title": QUALITY_TITLE, "metric": METRIC, "rows": QUALITY,
        "columns": [{"key": "axis1", "label": "站点"}, {"key": "count", "label": "记录数"}],
    }]}}}
    extend(parts, status="done")
    return parts


def generate(output):
    output.mkdir(parents=True, exist_ok=False)
    seed.write_archive(output / "synthetic_inspection.zip", seed.PROFILE, focused())
    fields = (*seed.FIELDS, *seed.ACTION_FIELDS)
    seed.write_rows(output / "initial.csv", fields, fixture_records(CASES))
    seed.write_rows(output / "append.csv", fields, fixture_records((("B", "done", 2),), start=9))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    generate(parser.parse_args().output)
