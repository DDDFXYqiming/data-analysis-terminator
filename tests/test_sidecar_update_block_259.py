from __future__ import annotations

import re
from pathlib import Path

import pytest

from tests.sidecar_policy import active_tools

ROOT = Path(__file__).resolve().parents[1]
SERVER = ROOT / "tools" / "pi-sidecar" / "block-tools.mjs"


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


def test_update_block_is_registered():
    src = _source()
    assert 'name: "update_block"' in src


def test_update_block_is_whitelisted():
    tools = active_tools()
    assert "update_block" in tools["registered"] and "update_block" in tools["edit"]
    for mode in ("read", "none", "reference", "design", "extend"):
        assert "update_block" not in tools[mode]


def test_schema_keeps_metric_and_patch_separate():
    src = _source()
    match = re.search(r"updateBlock: \{(.*?)\n  \},", src, re.S)
    assert match, "找不到 updateBlock 的 schema"
    body = match.group(1)
    assert "metric:" in body
    assert "patch:" in body


def test_patch_allows_unknown_keys():
    src = _source()
    match = re.search(r"patch: \{(.*?)\},", src, re.S)
    assert match
    assert "additionalProperties: true" in match.group(1)


def test_block_index_is_documented_as_1_based():
    src = _source()
    match = re.search(r"updateBlock: \{(.*?)\n  \},", src, re.S)
    body = match.group(1)
    assert "从 1 开始" in body


def test_metric_change_clears_data():
    front = (ROOT / "web" / "src" / "useEditorStructure.tsx").read_text(encoding="utf-8")
    assert "metricChanged ? { data: null, sample: false }" in front or (
        "metricChanged" in front and "data: null" in front
    ), "换指标没有清数据"


def test_tool_rejects_unknown_metric():
    chunk = _tool_block(_source(), "update_block")
    assert "不存在" in chunk, "没有对不存在的指标做拒绝"
    assert "list_metrics" in chunk or "现有可用" in chunk


def test_tool_requires_something_to_change():
    chunk = _tool_block(_source(), "update_block")
    assert "至少给一个" in chunk or "没说要改什么" in chunk


def test_tool_does_not_write_disk():
    chunk = _tool_block(_source(), "update_block")
    for forbidden in ("writeFile", "writeFileSync", "fs.write", "PUT /api/profiles"):
        assert forbidden not in chunk, f"出现了写盘动作：{forbidden}"


def test_frontend_dispatches_update_block():
    app = (ROOT / "web" / "src" / "App.tsx").read_text(encoding="utf-8")
    assert 'case "updateBlock"' in app
    assert "proposeUpdateBlock" in app


def test_proposal_keeps_metric_out_of_config():
    src = (ROOT / "web" / "src" / "useEditorStructure.tsx").read_text(encoding="utf-8")
    start = src.index("const proposeUpdateBlock")
    chunk = src[start: start + 4200]
    assert "config: { ...(target.config as object), ...configPatch }" in chunk, (
        "config 合并应当只用 configPatch（已剔除 metric），别把整个 patch 塞进去"
    )
