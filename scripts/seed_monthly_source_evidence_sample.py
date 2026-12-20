#!/usr/bin/env python3
"""Install an isolated synthetic monthly evidence sample, or write the next CSV batch."""
from __future__ import annotations

import argparse
import csv
from pathlib import Path
from tempfile import TemporaryDirectory

from terminator.config.profile import read_profile
from terminator.data import dataset

if __package__:
    from .seed_monthly_analysis_sample import example_rows
else:
    from seed_monthly_analysis_sample import example_rows

PROFILE = "monthly_source_evidence_sample"
ROOT = Path(__file__).resolve().parents[1] / "profiles" / PROFILE
FIELDS = ("id", "kind", "period", "region", "theme", "source", "source_period",
          "reference", "connection", "range_state", "declared", "suggestion")

THEMES = {
    "公共设备状态查询": "设备状态",
    "公共设备状态复核": "设备复核",
    "请求其他协助": "导航协助",
}


def reference(kind, ref, period, region, *, theme="设备状态", source_period=None, n=None, suggestion=None):
    label = {"history_receipt": "合成历史核对登记", "feedback_receipt": "合成地区反馈接入台账",
             "feedback_note": "合成地区反馈材料"}[kind]
    return dict(id=ref, kind=kind, period=period, region=region, theme=theme, source=label,
                source_period=source_period, reference=ref if source_period else None,
                connection=("已接入" if source_period else "未接入") if kind.endswith("_receipt") else None,
                range_state="纳入核对" if kind.endswith("_receipt") else None,
                declared=n, suggestion=suggestion)


def rows(next_month=False):
    events = [
        dict(id=r["record_id"], kind="event", period=r["period"], region=r["region"], theme=THEMES[r["content"]],
             source="合成当期流水", source_period=r["period"])
        for r in example_rows(next_month) if r["row_kind"] == "event"
    ]
    if not next_month:
        return events + [
            reference("history_receipt", "H01", "2026-01", "北区", source_period="2025-11", n=2),
            reference("history_receipt", "H02", "2026-01", "南区"),
            reference("history_receipt", "H03", "2026-02", "南区", source_period="2025-12", n=0),
            reference("history_receipt", "H04", "2026-02", "北区", source_period="2025-10", n=2),
            reference("feedback_receipt", "F01", "2026-01", "北区", source_period="2026-02", n=1),
            reference("feedback_note", "F02", "2026-01", "北区", source_period="2026-02",
                      suggestion="建议核实提示信息是否清楚"),
            reference("feedback_receipt", "F03", "2026-02", "北区"),
            reference("feedback_receipt", "F04", "2026-02", "南区", source_period="2026-02", n=0),
        ]
    return events + [
        reference("history_receipt", "H05", "2026-03", "北区", source_period="2025-11", n=1),
        reference("history_receipt", "H06", "2026-03", "南区"),
        reference("feedback_receipt", "F05", "2026-02", "南区", theme="设备复核", source_period="2026-03", n=1),
        reference("feedback_note", "F06", "2026-02", "南区", theme="设备复核", source_period="2026-03",
                  suggestion="建议复查记录的核对步骤"),
        reference("feedback_receipt", "F07", "2026-03", "北区", source_period="2026-03", n=1),
        reference("feedback_note", "F08", "2026-03", "北区", source_period="2026-03",
                  suggestion="建议确认记录填写指引"),
        reference("feedback_receipt", "F09", "2026-03", "南区"),
    ]


def write_csv(path: Path, *, next_month=False):
    with path.open("x", encoding="utf-8-sig", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=FIELDS)
        writer.writeheader()
        writer.writerows(rows(next_month))


def install(profile: Path):
    config = read_profile(str(profile))["data"]
    current = dataset.versions(profile, config)
    if current:
        return current[0].info()
    with TemporaryDirectory(prefix="dat-source-evidence-") as scratch:
        csv_path = Path(scratch) / "initial.csv"
        write_csv(csv_path)
        return dataset.import_local(profile, config, csv_path, replace=False, expected=0)["dataset"]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--next-csv", type=Path, metavar="PATH", help="仅写下一批合成 CSV，不覆盖已有文件")
    args = parser.parse_args()
    if args.next_csv:
        write_csv(args.next_csv, next_month=True)
        print(f"已写入 {args.next_csv}；请从样例方案追加导入")
    else:
        info = install(ROOT)
        print(f"源数据 v{info['version']} / {info['rowCount']} 行，可打开 ?profile={PROFILE}")


if __name__ == "__main__":
    main()
