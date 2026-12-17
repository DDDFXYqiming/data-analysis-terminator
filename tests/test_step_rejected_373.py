from __future__ import annotations

import re
from pathlib import Path

import pytest

from tests.sidecar_policy import tool_sources

ROOT = Path(__file__).resolve().parents[1]
SERVER = ROOT / "tools" / "pi-sidecar" / "server.mjs"


def _tool_block(src: str, name: str) -> str:
    marker = f'name: "{name}"'
    i = src.index(marker)
    start = src.rindex("pi.registerTool({", 0, i)
    nxt = src.find("pi.registerTool({", i)
    return src[start: nxt if nxt > 0 else len(src)]

def _src() -> str:
    if not SERVER.exists():
        pytest.skip("sidecar 不在这个检出里")
    return SERVER.read_text(encoding="utf-8") + tool_sources()


def test_end_event_checks_rejected_flag():
    src = _src()
    assert "details?.rejected" in src or "details.rejected" in src
    start = src.index('event.type === "tool_execution_end"')
    chunk = src[start:src.index("const ame =", start)]
    assert re.search(r"const rejectedNote\s*=[^;]*details\?\.rejected", chunk)
    failed = re.search(r"const failed\s*=\s*Boolean\(([^;]+)\);", chunk)
    assert failed, "没有合并 SDK 和业务失败状态"
    operands = {part.strip() for part in failed.group(1).split("||")}
    assert {"event.isError", "rejectedNote", "res0?.details?.needsProfile", "res0?.details?.ok === false"} <= operands
    assert 'stepState: failed ? "failed" : "done"' in chunk


def test_rejected_reason_is_surfaced():
    src = _src()
    start = src.index('event.type === "tool_execution_end"')
    chunk = src[start:src.index("const ame =", start)]
    assert "...(reason ? { stepError: reason } : {})" in chunk


def test_rejected_helper_exists():
    src = _src()
    assert "function rejected(" in src
    assert "rejected: String(" in src


def test_plan_check_failure_is_marked():
    src = _src()
    assert "details: { ok: false, count: findings.length, rejected: true }" in src


def test_out_of_range_is_marked():
    src = _src()
    idx = src.index("function outOfRange(")
    chunk = src[idx: idx + 700]
    assert "rejected" in chunk


def test_not_found_branches_are_marked():
    src = _src()
    assert "找不到" in src
    marked = len(re.findall(r"details: \{ rejected: true \}", src))
    assert marked >= 20, f"只标了 {marked} 处，拒绝分支没覆盖全"


def test_successful_metric_lookup_not_marked():
    src = _src()
    chunk = _tool_block(src, "get_metric_definition")
    idx = chunk.index("JSON.stringify(hit, null, 2)")
    tail = chunk[idx: idx + 200]
    assert "rejected" not in tail, "成功返回被标成了拒绝"


def test_report_structure_success_not_marked():
    src = _src()
    chunk = _tool_block(src, "get_report_structure")
    idx = chunk.index("块数")
    tail = chunk[idx: idx + 260]
    assert "rejected" not in tail, "成功返回被标成了拒绝"


def test_pending_proposal_is_not_rejection():
    src = _src()
    for name in ("add_chapter", "add_section", "add_block", "move_section",
                 "move_block", "duplicate_block", "update_block", "rename_section"):
        block = _tool_block(src, name)
        for m in re.finditer(r"applied: false[^}]*\}", block):
            assert "rejected" not in m.group(0), f"{name} 的待接受提案被标成了拒绝"


def test_needs_profile_is_not_rejection():
    src = _src()
    idx = src.index("function needProfile(")
    chunk = src[idx: idx + 1400]
    assert "rejected:" not in chunk
