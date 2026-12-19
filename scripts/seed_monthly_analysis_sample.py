#!/usr/bin/env python3
"""Seed DAT's isolated, entirely synthetic monthly analysis example."""
from __future__ import annotations

import argparse
import csv
from datetime import datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory

from terminator.config.profile import read_profile
from terminator.data import dataset

ROOT = Path(__file__).resolve().parents[1]
PROFILE = "monthly_analysis_sample"
_FIELDS = (
    "record_id", "row_kind", "day", "period", "region", "grid", "content",
    "raw_category", "mapping_key", "mapping_version", "record_source", "opened_at",
    "closed_at", "duration_minutes", "delivery_state", "declared_volume",
    "activity", "notice", "self_service", "verified_reduction",
)


def company_row(row_id, period, region, grid, content, *, raw="A01", notice=False,
                self_service=False, duration=12, activity=False, verified=None, source_duration=None, missing_end=False, day=8):
    opened = datetime.fromisoformat(f"{period}-{day:02d}T10:00")
    version = "v1" if period == "2026-01" else "v2"
    return dict(record_id=row_id, row_kind="event", period=period, day=opened.date().isoformat(),
                region=region, grid=grid, content=content, raw_category=raw,
                mapping_key=f"{version}:{raw}", mapping_version=version, record_source="虚构流水",
                opened_at=opened.isoformat(),
                closed_at=None if missing_end else (opened + timedelta(minutes=duration)).isoformat(),
                duration_minutes=duration if source_duration is None else source_duration, activity=activity, notice=notice,
                self_service=self_service, verified_reduction=verified)


def receipt(period, region, state, volume=None):
    return dict(record_id=f"audit-{period}-{region}", row_kind="receipt", period=period,
                day=period + "-01", region=region, record_source="虚构报送回执",
                delivery_state=state, declared_volume=volume)


def example_rows(next_month=False):
    repeats = "公共设备状态查询"
    if next_month:
        return [
            company_row("M001", "2026-03", "北区", "G01", repeats, notice=True, verified=0),
            receipt("2026-03", "北区", "已报", 1),
            receipt("2026-03", "南区", "已报", 0),
            receipt("2026-03", "新区", "已报", 0),
        ]
    return [
        company_row("J001", "2026-01", "北区", "G01", repeats, notice=True),
        company_row("J002", "2026-01", "北区", "G01", repeats, notice=True, self_service=True, duration=-8, source_duration=8),
        company_row("J003", "2026-01", "南区", "G01", repeats, self_service=True, missing_end=True),
        company_row("J004", "2026-01", "北区", "G02", "请求其他协助", raw="X01"),
        company_row("F001", "2026-02", "北区", "G01", repeats, notice=True, self_service=True, activity=True),
        company_row("F002", "2026-02", "北区", "G01", repeats, notice=True),
        company_row("F003", "2026-02", "北区", "G01", "公共设备状态复核", self_service=True, day=16),
        receipt("2026-01", "北区", "已报", 3),
        receipt("2026-01", "南区", "已报", 1),
        receipt("2026-01", "新区", "已报", 0),
        receipt("2026-02", "北区", "已报", 3),
        receipt("2026-02", "南区", "缺报"),
        receipt("2026-02", "新区", "未开办"),
    ]


def write_csv(path: Path, *, next_month: bool = False) -> None:
    with path.open("x", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=_FIELDS)
        writer.writeheader()
        writer.writerows(example_rows(next_month))


def install(profile: Path) -> dict:
    data = read_profile(str(profile))["data"]
    current = dataset.versions(profile, data)
    if current:
        return current[0].info()
    with TemporaryDirectory(prefix="dat-monthly-sample-") as scratch:
        path = Path(scratch) / "monthly-analysis.csv"
        write_csv(path)
        result = dataset.import_local(profile, data, path, replace=False, expected=0)
    return result["dataset"]


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--next-csv", metavar="PATH", type=Path,
                        help="只写入可从浏览器追加的三月 CSV，不替换已经存在的文件")
    args = parser.parse_args()
    if args.next_csv:
        write_csv(args.next_csv, next_month=True)
        print(f"已写入 {args.next_csv}；在方案中使用「导入数据」追加")
    else:
        state = install(ROOT / "profiles" / PROFILE)
        print(f"示例数据就绪：当前 v{state['version']}、{state['rowCount']} 行；打开 ?profile={PROFILE}")


if __name__ == "__main__":
    main()
