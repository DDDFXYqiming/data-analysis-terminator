#!/usr/bin/env python3
"""Load an isolated fully fictitious similarity review profile."""
from __future__ import annotations

import csv
from pathlib import Path
from tempfile import TemporaryDirectory

from terminator.config.profile import read_profile
from terminator.data import dataset

ROOT = Path(__file__).resolve().parents[1]
PROFILE = "monthly_similar_sample"
A = "SYNTHETIC_PRIVATE_ALPHA123456789"
B = "SYNTHETIC_PRIVATE_ALPHA123456780"
CASES = (
    ("2026-01", "北", "G01", "设备", A),
    ("2026-01", "北", "G01", "设备", A),
    ("2026-01", "南", "G01", "设备", B),
    ("2026-01", "北", "G01", "设备", B),
    ("2026-01", "北", "G01", "其他", "SYNTHETIC_PRIVATE_ALPHA123456781"),
    ("2026-02", "北", "G01", "设备", B),
    ("2026-02", "北", "G01", "设备", A),
    ("2026-02", "北", "", "设备", B),
    ("2026-03", "北", "G01", "设备", "XYZZYXWXYZ"),
    ("2026-01", "北", "G02", "设备", B),
    ("2026-01", "北", "G01", "设备", "QQQQQQQQQQ"),
)


def install(profile: Path):
    data = read_profile(str(profile))["data"]
    current = dataset.versions(profile, data)
    if current:
        return current[0].info()
    with TemporaryDirectory(prefix="dat-similar-sample-") as temp:
        source = Path(temp) / "synthetic-similar.csv"
        with source.open("w", encoding="utf-8-sig", newline="") as file:
            writer = csv.writer(file)
            writer.writerow(("record_id", "period", "day", "region", "grid", "theme", "content"))
            writer.writerows((f"private-id-{i:02}", period, period + "-12", province, grid, theme, body)
                             for i, (period, province, grid, theme, body) in enumerate(CASES, 1))
        receipt = dataset.import_local(profile, data, source, replace=False, expected=0)
    return receipt["dataset"]


if __name__ == "__main__":
    saved = install(ROOT / "profiles" / PROFILE)
    print(f"合成相似数据已就绪：v{saved['version']}、{saved['rowCount']} 行；打开 ?profile={PROFILE}")
