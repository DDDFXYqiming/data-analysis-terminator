#!/usr/bin/env python3
"""Install the synthetic monthly hierarchy, or write its append-only next CSV."""
from __future__ import annotations

import argparse
import csv
from pathlib import Path
from tempfile import TemporaryDirectory

from terminator.config.profile import read_profile
from terminator.data import dataset

PROFILE = "monthly_classification_sample"
ROOT = Path(__file__).resolve().parents[1] / "profiles" / PROFILE
FIELDS = ("id", "kind", "day", "period", "region", "primary_code", "secondary_code",
          "fact_count", "operating", "reporting", "declared")

BASE_FACTS = [
    ("01", "北区", "A10", "S1"), ("01", "北区", "A10", "S1"), ("01", "南区", "A10", "S2"),
    ("01", "北区", "A10", "UNK"), ("01", "南区", "B10", "S4"), ("01", "北区", "U00", ""),
    ("02", "北区", "A10", "S1"), ("02", "北区", "A10", "S2"), ("02", "北区", "A10", ""),
    ("02", "南区", "B10", "S4"), ("02", "南区", "B10", "S4"), ("02", "北区", "B10", "X00"),
    ("02", "北区", "C10", "UNK"),
]
BASE_RECEIPTS = [
    ("01", "北区", "A10", "已开办", "已报", 3), ("01", "南区", "A10", "已开办", "已报", 1),
    ("01", "东区", "A10", "已开办", "已报", 0), ("01", "南区", "B10", "已开办", "已报", 1),
    ("02", "北区", "A10", "已开办", "已报", 3), ("02", "南区", "A10", "已开办", "缺报", None),
    ("02", "东区", "A10", "未开办", None, None), ("02", "北区", "B10", "已开办", "已报", 1),
    ("02", "南区", "B10", "已开办", "已报", 2), ("02", "北区", "C10", "已开办", "已报", 1),
]
NEXT_FACTS = [
    ("03", "北区", "A10", "S2"), ("03", "北区", "A10", "S2"), ("03", "南区", "A10", "S2"),
    ("03", "北区", "A10", "UNK"), ("03", "南区", "B10", "S4"),
]
NEXT_RECEIPTS = [
    ("03", "北区", "A10", "已开办", "已报", 3), ("03", "南区", "A10", "已开办", "已报", 1),
    ("03", "东区", "A10", "已开办", "已报", 0), ("03", "南区", "B10", "已开办", "已报", 1),
    ("03", "北区", "B10", "已开办", "已报", 0), ("03", "北区", "C10", "已开办", "已报", 0),
]


def rows(next_month=False):
    for i, (month, region, primary, secondary) in enumerate(NEXT_FACTS if next_month else BASE_FACTS, 1):
        yield (f"F{month}-{i:02}", "event", f"2026-{month}-12", f"2026-{month}", region, primary, secondary,
               1, None, None, None)
    for i, (month, region, primary, operating, reporting, declared) in enumerate(
            NEXT_RECEIPTS if next_month else BASE_RECEIPTS, 1):
        yield (f"R{month}-{i:02}", "receipt", f"2026-{month}-12", f"2026-{month}", region, primary, None,
               None, operating, reporting, declared)


def write_csv(path: Path, *, next_month=False):
    with path.open("x", encoding="utf-8-sig", newline="") as stream:
        writer = csv.writer(stream)
        writer.writerow(FIELDS)
        writer.writerows(rows(next_month))


def install(profile: Path):
    config = read_profile(str(profile))["data"]
    current = dataset.versions(profile, config)
    if current:
        return current[0].info()
    with TemporaryDirectory(prefix="dat-classification-sample-") as scratch:
        source = Path(scratch) / "classification.csv"
        write_csv(source)
        return dataset.import_local(profile, config, source, replace=False, expected=0)["dataset"]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--next-csv", type=Path, metavar="PATH", help="仅写三月合成 CSV，不覆盖已有文件")
    options = parser.parse_args()
    if options.next_csv:
        write_csv(options.next_csv, next_month=True)
        print(f"已写入 {options.next_csv}；请从样例方案追加导入")
    else:
        info = install(ROOT)
        print(f"合成分类 v{info['version']} / {info['rowCount']} 行，可打开 ?profile={PROFILE}")


if __name__ == "__main__":
    main()
