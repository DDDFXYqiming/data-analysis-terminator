from __future__ import annotations

import re
from pathlib import Path

import pytest

from tests.sidecar_policy import active_tools

ROOT = Path(__file__).resolve().parents[1]
SERVER = ROOT / "tools" / "pi-sidecar" / "ledger-tools.mjs"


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


def test_propose_ledger_is_registered():
    assert 'name: "propose_ledger"' in _source()


def test_propose_ledger_is_whitelisted():
    tools = active_tools()
    assert "propose_ledger" in tools["registered"] and "propose_ledger" in tools["edit"]
    for mode in ("read", "none", "reference", "design", "extend"):
        assert "propose_ledger" not in tools[mode]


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


def test_schema_uses_disk_shape_not_panel_shape():
    src = _source()
    match = re.search(r"proposeLedger: \{(.*?)\n  \},", src, re.S)
    assert match, "找不到 proposeLedger 的 schema"
    body = match.group(1)
    assert "sheetName" in body, "schema 的对外参数名用 camelCase（模型更好写）"
    chunk = _tool_block(src, "propose_ledger")
    assert "sheet_name:" in chunk or 'sheet_name' in chunk, "没有转成磁盘形状的 sheet_name"


def test_config_carries_metric_and_sheets():
    chunk = _tool_block(_source(), "propose_ledger")
    assert "metric," in chunk or "metric:" in chunk
    assert "sheets" in chunk


def test_tool_rejects_unknown_metric():
    chunk = _tool_block(_source(), "propose_ledger")
    assert "不存在" in chunk
    assert "list_metrics" in chunk or "现有可用" in chunk


def test_tool_rejects_empty_workbook():
    chunk = _tool_block(_source(), "propose_ledger")
    assert "至少给一张工作表" in chunk or "sheetName" in chunk
    assert "没写取哪段行数据" in chunk or "rows" in chunk
    assert "没选列" in chunk or "columns" in chunk


def test_tool_detects_new_vs_modify():
    chunk = _tool_block(_source(), "propose_ledger")
    assert "isNew" in chunk
    assert "ledgers" in chunk, "没有读现有台账就分不清新增和修改"


def test_frontend_dispatches_ledger_proposal():
    app = (ROOT / "web" / "src" / "App.tsx").read_text(encoding="utf-8")
    assert 'case "ledgerProposal"' in app
    assert "setLedgerProposal" in app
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
    src = (ROOT / "web" / "src" / "components" / "Ledgers.tsx").read_text(encoding="utf-8")
    assert "应用到草稿" in src
    assert "仍需点「保存」" in src or "还需点" in src or "记得点保存" in src
