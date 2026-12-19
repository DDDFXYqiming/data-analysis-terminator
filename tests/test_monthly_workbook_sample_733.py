from __future__ import annotations

from collections import Counter
import shutil

from docx import Document
from openpyxl import load_workbook
from openpyxl.utils.cell import range_to_tuple

from scripts.seed_monthly_workbook_sample import PROFILE, ROOT, install, write_csv
from terminator.agent_core import TerminatorAgent
from terminator.config.profile import read_profile
from terminator.data import dataset, link_sources

LOGICAL = [
    "月度总览", "地区月量", "地市区县网格", "全国类别与主题", "地区分类及主题", "地区报送回执",
    "人员分母", "分类版本留痕", "同期分类候选流向", "分母核对", "评分口径", "主题低评分", "低评分脱敏证据",
    "时间倒挂及剔除", "精确重复两窗口", "账期地区网格重复", "一至二月可比变化", "治理动作及试算",
    "治理联合及重叠", "脱敏来源索引",
]


def verify_workbook(excel_path, word_path, version: int, grid_capacity: int) -> None:
    month_counts = {"2026-01": 4, "2026-02": 3}
    if version == 2:
        month_counts["2026-03"] = 1
    n = sum(month_counts.values())
    grids = 3 + version
    parts = [min(grid_capacity, grids - i) for i in range(0, grids, grid_capacity)]
    expected_sheets = list(LOGICAL)
    expected_sheets[3:3] = [f"地市区县网格 (续{i})" for i in range(2, len(parts) + 1)]
    workbook = load_workbook(excel_path)
    assert workbook.sheetnames == ["目录", *expected_sheets]
    cover = workbook["目录"]
    cover_rows = list(cover.iter_rows(min_row=2))
    assert len(cover_rows) == len(expected_sheets)
    logical = {}
    for name, entry in zip(expected_sheets, cover_rows, strict=True):
        link = entry[0].hyperlink
        assert link and not link.target
        sheet, (column, row, _, _) = range_to_tuple(link.location)
        assert (sheet, column, row) == (name, 1, 1)
        exported = list(workbook[sheet].iter_rows(min_row=row, values_only=True))
        assert len(exported) - 1 == entry[6].value and len(exported) > 1
        assert all(isinstance(h, str) and h for h in exported[0])
        assert not any(mark in str(entry[9].value) for mark in ("找不到配置行集", "找不到列", "未写入全部"))
        group = logical.setdefault(entry[1].value, [exported[0]])
        assert group[0] == exported[0]
        group.extend(exported[1:])
    assert set(logical) == set(LOGICAL)
    assert [workbook[title].max_row - 1 for title in expected_sheets[2:2+len(parts)]] == parts

    def values(title):
        return logical[title][1:]

    assert values("月度总览") == [(month, count, count) for month, count in month_counts.items()]
    for title in ("地区月量", "地市区县网格", "全国类别与主题", "地区分类及主题", "分类版本留痕"):
        rollup = Counter()
        for row in values(title):
            rollup[row[0]] += row[-1]
        assert rollup == month_counts, title
    grid = {(r[0], r[1], r[4]): r[-1] for r in values("地市区县网格")}
    assert grid["2026-01", "北区", "G01"] == 2 and grid["2026-01", "南区", "G01"] == 1
    receipts = {(r[0], r[1]): (r[2], r[3]) for r in values("地区报送回执")}
    assert receipts["2026-01", "新区"] == ("已报", 0)
    assert receipts["2026-02", "南区"] == ("缺报", None)
    assert receipts["2026-02", "新区"] == ("未开办", None)
    assert len(receipts) == (6 if version == 1 else 9)
    if version == 2:
        assert receipts["2026-03", "北区"] == ("已报", 1)
        assert receipts["2026-03", "南区"] == ("已报", 0)
    people = {(r[0], r[1]): r[2:5] for r in values("人员分母")}
    assert people["2026-01", "北区"] == (3, 10, 30)
    assert people["2026-01", "南区"] == (1, None, None)
    assert people["2026-02", "北区"] == (3, 0, None)
    if version == 2:
        assert people["2026-03", "北区"] == (1, 20, 5)
    assert values("同期分类候选流向") == [("2026-01", "入口引导", "设备检修", 2)]
    assert values("分母核对") == [(n, n-1, 3, n-4)]
    scores = (1, 4, 2, 50, 7, 1, 1) if version == 1 else (2, 5, 3, 60, 10, 1, 1)
    assert values("评分口径") == [scores]
    assert values("主题低评分")[0] == ("设备状态", *scores[1:4])
    assert len(values("低评分脱敏证据")) == scores[2]
    duration = values("时间倒挂及剔除")
    assert [sum(row[i] for row in duration) for i in (3, 5, 6, 8)] == [n, 1, 1, 0]
    assert values("精确重复两窗口") == [(n-4, 2)]
    assert sum(row[-1] for row in values("账期地区网格重复")) == 2
    bridge = {row[0]: row[1:4] for row in values("一至二月可比变化")}
    assert bridge == {"北区": (3, 3, 0), "南区": (1, None, None), "新区": (0, None, None)}
    actions = {row[0]: row[1:] for row in values("治理动作及试算")}
    observed = None if version == 1 else 0
    assert actions["通知核实"] == (n-3, n-4, 2, 1, observed)
    assert actions["自助引导"] == (4, 1, 0, 0, None)
    assert values("治理联合及重叠") == [(n-1, 2, observed)]
    traces = values("脱敏来源索引")
    assert len(traces) == n and {"000001", "123456789012345678"} <= {r[3] for r in traces}
    assert all(cell.data_type == "s" for cell in workbook["脱敏来源索引"]["D"][1:])
    assert all("公共设备状态查询" not in str(rows) and "无法解析" not in str(rows)
               for rows in logical.values())
    word = Document(word_path)
    summary = [tuple(cell.text for cell in row.cells) for table in word.tables for row in table.rows]
    assert summary[-2:] == [("账期", "事项（件）", "唯一事项（件）"), ("2026-01", "4", "4")]
    workbook.close()


def test_reusable_sample_exports_real_workbook_and_word_after_append(tmp_path):
    profile = tmp_path / "profiles" / PROFILE
    shutil.copytree(ROOT / "profiles" / PROFILE, profile, ignore=shutil.ignore_patterns(".dat", "runs", "*.db"))
    first = install(profile)
    assert (first["version"], first["rowCount"]) == (1, 13)
    cfg = read_profile(str(profile))["data"]
    aux = link_sources.auxiliary_current(profile, cfg)
    assert aux.version == 1

    def generate(version, root):
        agent = TerminatorAgent()
        exported = agent.generate_report(root, profile_path=str(profile))
        verify_workbook(exported["ledger"], exported["docx"], version, grid_capacity=3)
        assert {x["format"]: (x["status"], x["rows"]) for x in agent.last_finding_review["artifactChecks"]} == {
            "markdown": ("verified", 1), "html": ("verified", 1), "docx": ("verified", 1), "xlsx": ("verified", version + 1)
        }

    generate(1, tmp_path / "initial")
    next_csv = tmp_path / "march.csv"
    write_csv(next_csv, next_month=True, profile=profile)
    result = dataset.import_local(profile, cfg, next_csv, replace=False, expected=1)["dataset"]
    assert (result["version"], result["rowCount"]) == (2, 17)
    assert install(profile) == result and link_sources.auxiliary_current(profile, cfg).version == aux.version
    generate(2, tmp_path / "appended")
