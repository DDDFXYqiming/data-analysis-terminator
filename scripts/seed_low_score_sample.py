#!/usr/bin/env python3
"""Create DAT's isolated, fictitious score review sample without replacing a dataset."""
from __future__ import annotations

import csv
from pathlib import Path
from tempfile import TemporaryDirectory

from terminator.config.profile import read_profile
from terminator.data import dataset

ROOT = Path(__file__).resolve().parents[1]
PROFILE = "monthly_score_sample"
SCORES = (
    ("2026-01", "北", "服务", "0"),
    ("2026-01", "北", "服务", "2"),
    ("2026-01", "北", "服务", "3"),
    ("2026-02", "北", "服务", "格式错误"),
    ("2026-02", "北", "服务", ""),
    ("2026-02", "北", "服务", "9"),
    ("2026-01", "南", "设施", "5"),
    ("2026-02", "南", "设施", ""),
    ("2026-02", "南", "设施", "3"),
    ("2026-02", "南", "设施", "-1"),
    ("2026-03", "南", "交接", ""),
    ("2026-03", "南", "交接", "不可解析"),
    ("2026-02", "南", "", "2"),
)


def install(profile: Path):
    data = read_profile(str(profile))["data"]
    current = dataset.versions(profile, data)
    if current:
        return current[0].info()
    with TemporaryDirectory(prefix="dat-score-sample-") as temp:
        source = Path(temp) / "synthetic-scores.csv"
        with source.open("w", encoding="utf-8-sig", newline="") as file:
            writer = csv.writer(file)
            writer.writerow(("record_id", "period", "day", "region", "theme", "score_raw"))
            writer.writerows((f"score-{i:02}", period, period + "-12", region, theme, score)
                             for i, (period, region, theme, score) in enumerate(SCORES, 1))
        receipt = dataset.import_local(profile, data, source, replace=False, expected=0)
    return receipt["dataset"]


if __name__ == "__main__":
    saved = install(ROOT / "profiles" / PROFILE)
    print(f"合成评分已就绪：v{saved['version']}、{saved['rowCount']} 行；打开 ?profile={PROFILE}")
