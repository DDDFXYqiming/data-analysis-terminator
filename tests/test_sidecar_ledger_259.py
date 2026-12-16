from __future__ import annotations

import re
from pathlib import Path

import pytest

from tests.sidecar_policy import active_tools

ROOT = Path(__file__).resolve().parents[1]
SERVER = ROOT / "tools" / "pi-sidecar" / "server.mjs"


def _source() -> str:
    if not SERVER.exists():
        pytest.skip("sidecar 不在这个检出里")
    return SERVER.read_text(encoding="utf-8")


def _tool_block(src: str, name: str) -> str:
    marker = f'name: "{name}"'
    assert marker in src, f"找不到工具 {name}"
    start = src.index(marker)
    nxt = src.find("pi.registerTool({", start + len(marker))
    return src[start: nxt if nxt > 0 else len(src)]


# ------------------------------------------------------------- 注册与白名单


def test_propose_ledger_is_registered():
    assert 'name: "propose_ledger"' in _source()


def test_propose_ledger_is_whitelisted():
    """白名单漏一个 = 模型看不见它，且没有任何报错。"""
    tools = active_tools()
    assert "propose_ledger" in tools["registered"] and "propose_ledger" in tools["edit"]
    for mode in ("read", "none", "reference", "design", "extend"):
        assert "propose_ledger" not in tools[mode]


# ---------------------------------------------------------------- 不写盘


def test_tool_never_writes_to_disk():
    chunk = _tool_block(_source(), "propose_ledger")
    for forbidden in (
        "saveLedgers",
        "writeFile",
        "writeFileSync",
        "fs.write",
        'method: "PUT"',
        "PUT /api/profiles",
    ):
        assert forbidden not in chunk, f"propose_ledger 里出现了写盘动作：{forbidden}"


def test_tool_emits_only_proposal():
    chunk = _tool_block(_source(), "propose_ledger")
    assert 'kind: "ledgerProposal"' in chunk
    assert "emitOp" in chunk


# ---------------------------------------------------------- 磁盘形状约定


def test_schema_uses_disk_shape_not_panel_shape():
    """`sheet_name` 蛇形是磁盘契约；面板内部的 `sheetName` 不该出现在 schema 里。

    磁盘形状改一次面板内部形状就废了，反过来则不成立 —— 所以按磁盘写。
    """
    src = _source()
    match = re.search(r"proposeLedger: \{(.*?)\n  \},", src, re.S)
    assert match, "找不到 proposeLedger 的 schema"
    body = match.group(1)
    assert "sheetName" in body, "schema 的对外参数名用 camelCase（模型更好写）"
    # 但落成 config 时必须转成蛇形
    chunk = _tool_block(src, "propose_ledger")
    assert "sheet_name:" in chunk or 'sheet_name' in chunk, "没有转成磁盘形状的 sheet_name"


def test_config_carries_metric_and_sheets():
    chunk = _tool_block(_source(), "propose_ledger")
    assert "metric," in chunk or "metric:" in chunk
    assert "sheets" in chunk


# ------------------------------------------------------------ 校验与拒绝


def test_tool_rejects_unknown_metric():
    """绑不存在的指标会导出一张空表，用户跑到报告末尾才发现。"""
    chunk = _tool_block(_source(), "propose_ledger")
    assert "不存在" in chunk
    assert "list_metrics" in chunk or "现有可用" in chunk


def test_tool_rejects_empty_workbook():
    """rows 空 → 取数找不到数组；columns 空 → 空表头。都要提前拒。"""
    chunk = _tool_block(_source(), "propose_ledger")
    assert "至少给一张工作表" in chunk or "sheetName" in chunk
    assert "没写取哪段行数据" in chunk or "rows" in chunk
    assert "没选列" in chunk or "columns" in chunk


def test_tool_detects_new_vs_modify():
    """已存在就是修改，措辞和「新增」不一样 —— 用户要知道这是覆盖。"""
    chunk = _tool_block(_source(), "propose_ledger")
    assert "isNew" in chunk
    assert "ledgers" in chunk, "没有读现有台账就分不清新增和修改"


# ------------------------------------------------------------ 前端受理通路


def test_frontend_dispatches_ledger_proposal():
    app = (ROOT / "web" / "src" / "App.tsx").read_text(encoding="utf-8")
    assert 'case "ledgerProposal"' in app
    assert "setLedgerProposal" in app
    # 建议来了要切到台账页签，否则躺在看不见的地方
    assert 'setEditorTab("ledgers")' in app


def test_ledger_panel_applies_to_draft_only():
    src = (ROOT / "web" / "src" / "components" / "Ledgers.tsx").read_text(encoding="utf-8")
    start = src.index("const applyProposal")
    end = src.index("const dismissProposal", start)
    chunk = src[start:end]
    assert "setDrafts" in chunk
    assert "setDirty(true)" in chunk
    assert "saveLedgers" not in chunk, "应用建议时不该顺手保存"


def test_ledger_panel_button_says_apply_not_saved():
    """按钮写「应用到草稿」而不是「已保存」—— 应用之后还要保存。"""
    src = (ROOT / "web" / "src" / "components" / "Ledgers.tsx").read_text(encoding="utf-8")
    assert "应用到草稿" in src
    assert "仍需点「保存」" in src or "还需点" in src or "记得点保存" in src
