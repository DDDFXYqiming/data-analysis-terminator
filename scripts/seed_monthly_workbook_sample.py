#!/usr/bin/env python3
"""Install or extend the isolated, entirely synthetic monthly XLSX delivery example."""
from __future__ import annotations

import argparse
import csv
from pathlib import Path
from tempfile import TemporaryDirectory

from terminator.config.profile import read_profile
from terminator.data import dataset, link_sources

if __package__:
    from .seed_monthly_analysis_sample import example_rows
else:
    from seed_monthly_analysis_sample import example_rows

ROOT = Path(__file__).resolve().parents[1]
PROFILE = "monthly_workbook_sample"

_EXTRA = {
    # Fictional locality hierarchy; G01 deliberately occurs in two different places.
    "J001": ("青城", "北县", "设备状态", "2", "000001"),
    "J002": ("青城", "北县", "设备状态", "4", "123456789012345678"),
    "J003": ("蓝城", "南县", "设备状态", "无法解析", "000003"),
    "J004": ("岚城", "东县", "协助", None, "000004"),
    "F001": ("青城", "北县", "设备状态", "1", "000005"),
    "F002": ("青城", "北县", "设备状态", "5", "000006"),
    "F003": ("青城", "北县", "设备复核", "9", "000007"),
    "M001": ("青城", "北县", "设备状态", "0", "000008"),
}
_AUX = """账期,地区,人员,规则编码,建议分类
2026-01,北区,10,A01,设备检修
2026-01,南区,,A01,入口引导
2026-02,北区,0,A01,
2026-03,北区,20,A01,设备检修
""".encode()


def rows(next_month: bool = False):
    for source in example_rows(next_month):
        additions = _EXTRA.get(source["record_id"])
        if additions:
            city, county, topic, score, evidence_id = additions
            yield {**source, "city": city, "county": county, "topic": topic, "score_raw": score,
                   "evidence_id": evidence_id, "receipt_action": "notice" if source["record_id"] == "M001" else None}
        else:
            yield source


def write_csv(path: Path, *, next_month: bool = False, profile: Path = ROOT / "profiles" / PROFILE) -> None:
    data = read_profile(str(profile))["data"]
    with path.open("x", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=data["required_fields"])
        writer.writeheader()
        writer.writerows(rows(next_month))


def install(profile: Path) -> dict:
    data = read_profile(str(profile))["data"]
    current = dataset.versions(profile, data)
    if current:
        result = current[0].info()
    else:
        with TemporaryDirectory(prefix="dat-monthly-workbook-") as scratch:
            path = Path(scratch) / "initial.csv"
            write_csv(path, profile=profile)
            result = dataset.import_local(profile, data, path, replace=False, expected=0)["dataset"]
    if link_sources.auxiliary_current(profile, data) is None:
        link_sources.publish_auxiliary(profile, data, _AUX, expected=0)
    return result


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--next-csv", metavar="PATH", type=Path, help="创建用于浏览器追加的三月 CSV，不覆盖已存在文件")
    args = parser.parse_args()
    if args.next_csv:
        write_csv(args.next_csv, next_month=True)
        print(f"已写入 {args.next_csv}；请在示例方案中追加导入")
    else:
        state = install(ROOT / "profiles" / PROFILE)
        print(f"交付样例 v{state['version']} / {state['rowCount']} 源行；打开 ?profile={PROFILE}")


if __name__ == "__main__":
    main()
