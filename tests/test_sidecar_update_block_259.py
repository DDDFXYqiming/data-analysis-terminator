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
    """切出某个工具的注册片段（到下一个 registerTool 为止）。"""
    marker = f'name: "{name}"'
    assert marker in src, f"找不到工具 {name}"
    start = src.index(marker)
    nxt = src.find("pi.registerTool({", start + len(marker))
    return src[start: nxt if nxt > 0 else len(src)]


# ------------------------------------------------------------- 注册与白名单


def test_update_block_is_registered():
    src = _source()
    assert 'name: "update_block"' in src


def test_update_block_is_whitelisted():
    """白名单漏一个 = 模型看不见它，且没有任何报错。"""
    tools = active_tools()
    assert "update_block" in tools["registered"] and "update_block" in tools["edit"]
    for mode in ("read", "none", "reference", "design", "extend"):
        assert "update_block" not in tools[mode]


# ------------------------------------------------------------------ schema


def test_schema_keeps_metric_and_patch_separate():
    """`metric` 与 `patch` 是两个参数，不能合成一个。"""
    src = _source()
    match = re.search(r"updateBlock: \{(.*?)\n  \},", src, re.S)
    assert match, "找不到 updateBlock 的 schema"
    body = match.group(1)
    assert "metric:" in body
    assert "patch:" in body


def test_patch_allows_unknown_keys():
    """`patch` 必须放开 additionalProperties。

    表格要 `columns`、图表要 `rows`/`label`/`value`、文本要 `text` ——
    逐个写死等于给渲染器维护一份镜像 schema，而它一定会过期。
    """
    src = _source()
    match = re.search(r"patch: \{(.*?)\},", src, re.S)
    assert match
    assert "additionalProperties: true" in match.group(1)


def test_block_index_is_documented_as_1_based():
    src = _source()
    match = re.search(r"updateBlock: \{(.*?)\n  \},", src, re.S)
    body = match.group(1)
    assert "从 1 开始" in body


# ---------------------------------------------------------------- 行为约定


def test_metric_change_clears_data():
    """换指标必须清 `data`，否则旧数值会配新字段名。"""
    # 前端那条路径
    front = (ROOT / "web" / "src" / "useEditorStructure.tsx").read_text(encoding="utf-8")
    assert "metricChanged ? { data: null, sample: false }" in front or (
        "metricChanged" in front and "data: null" in front
    ), "换指标没有清数据"


def test_tool_rejects_unknown_metric():
    """绑一个不存在的指标要当场拒绝，别造出一个永远空的块。"""
    chunk = _tool_block(_source(), "update_block")
    assert "不存在" in chunk, "没有对不存在的指标做拒绝"
    # 拒绝时要给出真实候选，否则用户只能靠猜
    assert "list_metrics" in chunk or "现有可用" in chunk


def test_tool_requires_something_to_change():
    """`metric` 和 `patch` 都不给时直接说清楚，不要提交一个空改动。"""
    chunk = _tool_block(_source(), "update_block")
    assert "至少给一个" in chunk or "没说要改什么" in chunk


def test_tool_does_not_write_disk():
    """和其它写工具一样，只发提案。"""
    chunk = _tool_block(_source(), "update_block")
    for forbidden in ("writeFile", "writeFileSync", "fs.write", "PUT /api/profiles"):
        assert forbidden not in chunk, f"出现了写盘动作：{forbidden}"


# ------------------------------------------------------------ 前端受理通路


def test_frontend_dispatches_update_block():
    app = (ROOT / "web" / "src" / "App.tsx").read_text(encoding="utf-8")
    assert 'case "updateBlock"' in app
    assert "proposeUpdateBlock" in app


def test_proposal_keeps_metric_out_of_config():
    """提案函数里 `metric` 不能落进 config —— 渲染和取数都读 `block.metric`。"""
    src = (ROOT / "web" / "src" / "useEditorStructure.tsx").read_text(encoding="utf-8")
    start = src.index("const proposeUpdateBlock")
    chunk = src[start: start + 4200]
    assert "config: { ...(target.config as object), ...configPatch }" in chunk, (
        "config 合并应当只用 configPatch（已剔除 metric），别把整个 patch 塞进去"
    )
