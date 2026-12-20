#!/usr/bin/env python3
"""Write a small synthetic, two-period #801 acceptance pack. Does not touch any database."""
from __future__ import annotations

import argparse
import csv
import json
from pathlib import Path

from openpyxl import Workbook

FEB = [
    ("F1", "001", "同标签", "线路", "其他", "主题", "同标签"),
    ("F2", "001", "同标签", "线路", "其他", "主题", "同标签"),
    ("F3", "002", "同标签", "服务", "其他", "主题", "同标签"),
    ("F4", "002", "同标签变体", "服务", "其他", "文本", "检查线索"),
    ("F5", "003", "无关", "服务", "例外", "异常", "小样本"),
]
MAR = [
    ("M1", "002", "同标签", "线路", "其他", "主题", "同标签"),
    ("M2", "002", "同标签", "服务", "其他", "主题", "同标签"),
    ("M3", "001", "无关", "线路", "预警", "异常", "小样本"),
    ("M4", "002", "同标签变体", "服务", "其他", "文本", "检查线索"),
]
FACT = ("工单", "地区", "标签", "父类", "子类", "证据类型", "证据键", "日期", "月份", "账期")
STAFF = ("月份", "区域", "人数")
FEEDBACK = ("月份", "区域", "回执编号", "回执状态", "反馈", "回复")
CLASS = ("月份", "父类", "子类", "定义", "别名")
REVIEW = ("月份", "证据类型", "证据键", "原因假设", "人工建议", "待核", "锁定", "证据标记")
HISTORY = ("历史键", "标签", "原地区", "历史期", "历史状态", "历史事实", "非业务字段")
EXPECT = {
    "2026-02": {
        "history": [["H-A", 3, 2], ["H-B", 3, 1]], "history_unique": [3, 3],
        "feedback": [["001", 0, 0], ["002", 1, 1]], "staff": [["001", 0], ["002", 7]],
        "same_child": [["线路", "其他", "线路其他事项", 2], ["服务", "其他", "服务其他事项", 2]],
        "review": [["主题", "同标签", 3], ["文本", "检查线索", 1], ["主题", "只有人工证据", None]],
    },
    "2026-03": {
        "history": [["H-A", 2, 0], ["H-B", 2, 2]], "history_unique": [2, 2],
        "feedback": [["002", 1, 0]], "staff": [["001", 0], ["002", 9]],
        "same_child": [["线路", "其他", "线路其他事项", 1], ["服务", "其他", "服务其他事项", 2]],
        "review": [["主题", "同标签", 2], ["文本", "检查线索", 1], ["主题", "只有人工证据", None]],
    },
}


def facts():
    for month, rows in (("02", FEB), ("03", MAR)):
        period = "2026-"+month
        result = [r + (f"{period}-{i:02d}", "2026"+month, period) for i, r in enumerate(rows, 1)]
        yield month, result


def build(output: Path):
    output.mkdir(parents=True, exist_ok=False)

    def write(name, columns, rows):
        with (output / name).open("x", newline="", encoding="utf-8-sig") as out:
            table = csv.writer(out)
            table.writerow(columns)
            table.writerows(rows)

    for month, rows in facts():
        write(f"facts-{month}.csv", FACT, rows)
    write("persons-v1.csv", STAFF, [("2026-02", "001", 0), ("2026-02", "002", 7)])
    write("persons-v2.csv", STAFF, [("2026-02", "001", 0), ("2026-02", "002", 7),
                                  ("2026-03", "001", 0), ("2026-03", "002", 9)])
    write("feedback.csv", FEEDBACK, [
        ("2026-02","001","R1","无反馈","",""),
        ("2026-02","002","R2","待回复","已收到合成反馈",""),
        ("2026-03","002","R3","已收到","本期合成反馈","已登记答复"),
    ])
    write("categories.csv", CLASS, [
        (period, parent, "其他", description, nickname)
        for period in EXPECT for parent, description, nickname in
        (("线路","线路其他事项","别名甲"),("服务","服务其他事项","别名乙"))
    ])
    write("manual-review.csv", REVIEW, [
        ("2026-02","主题","同标签","待确认假设","先核对原样本","对照业务时点","否",""),
        ("2026-02","文本","检查线索","人工审阅既有说法","保留并复核","核查计数","是","旧核对标记"),
        ("2026-02","主题","只有人工证据","","补充本期事实","待接入","否",""),
        ("2026-03","主题","同标签","只核三月","查新样本","三月账期","否",""),
        ("2026-03","文本","检查线索","继续人工复核","","看定义","是","旧核对标记"),
        ("2026-03","主题","只有人工证据","","等待来源","无可用事实","否",""),
    ])
    book = Workbook()
    book.active.title = "说明"
    book.active.append(["此页不作为数据表"])
    sheet = book.create_sheet("历史问题")
    sheet.append(["以下历史与事实完全合成"])
    sheet.append(HISTORY)
    sheet.append(["H-A","同标签","001","2025-03","待核","合成旧事项甲","不入方案"])
    sheet.append(["H-B","同标签","002","2025-07","曾回执","合成旧事项乙","不入方案"])
    book.save(output / "history.xlsx")
    (output / "expected.json").write_text(json.dumps(EXPECT, ensure_ascii=False, indent=2)+"\n", encoding="utf-8")


if __name__ == "__main__":
    user = argparse.ArgumentParser(description=__doc__)
    user.add_argument("output", type=Path, help="应为尚不存在的输出目录")
    build(user.parse_args().output)
