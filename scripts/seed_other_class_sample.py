#!/usr/bin/env python3
"""Seed or write an append file for DAT's fictitious Other-class breakdown."""
from __future__ import annotations

import argparse
import csv
from pathlib import Path
from tempfile import TemporaryDirectory

from terminator.config.profile import read_profile
from terminator.data import dataset

ROOT = Path(__file__).resolve().parents[1]
PROFILE = "monthly_other_sample"
BASE = (
    ("2026-01", "北", "event", "其他", "C01"),
    ("2026-01", "北", "event", "其他", "C01"),
    ("2026-01", "南", "event", "其他", "C02"),
    ("2026-01", "北", "event", "其他", ""),
    ("2026-01", "北", "event", "设施", "C01"),
    ("2026-01", "南", "event", "", "C02"),
    ("2026-02", "北", "event", "其他", "C02"),
    ("2026-02", "南", "event", "其他", "未登记码"),
    ("2026-02", "北", "receipt", "其他", "C02"),
    ("2026-02", "南", "event", "设施", "C01"),
)
NEXT = (
    ("2026-03", "北", "event", "其他", "C01"),
    ("2026-03", "南", "event", "其他", "C02"),
    ("2026-03", "南", "event", "其他", "待补码"),
    ("2026-03", "北", "event", "设施", "C02"),
)


def write_csv(path: Path, *, next_month: bool = False):
    with path.open("x", encoding="utf-8-sig", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(("record_id", "period", "day", "region", "kind", "original_class", "review_code"))
        writer.writerows((f"synthetic-other-{i:02}", period, period + "-12", region, kind, parent, code)
                         for i, (period, region, kind, parent, code) in enumerate(
                             NEXT if next_month else BASE, 1 + (len(BASE) if next_month else 0)))


def install(profile: Path):
    data = read_profile(str(profile))["data"]
    versions = dataset.versions(profile, data)
    if versions:
        return versions[0].info()
    with TemporaryDirectory(prefix="dat-other-class-sample-") as temp:
        source = Path(temp) / "synthetic-other.csv"
        write_csv(source)
        receipt = dataset.import_local(profile, data, source, replace=False, expected=0)
    return receipt["dataset"]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--next-csv", type=Path, help="只写入下一期合成 CSV，不替换已有文件")
    args = parser.parse_args()
    if args.next_csv:
        write_csv(args.next_csv, next_month=True)
        print(f"三月合成文件已写入 {args.next_csv}；请从浏览器追加")
    else:
        state = install(ROOT / "profiles" / PROFILE)
        print(f"其他类合成数据就绪：v{state['version']}、{state['rowCount']} 行；打开 ?profile={PROFILE}")


if __name__ == "__main__":
    main()
