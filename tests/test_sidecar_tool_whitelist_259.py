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


def _registered_names(src: str) -> set[str]:
    """所有 `pi.registerTool({ ... name: "x" ... })` 里的名字。"""
    return set(re.findall(r'pi\.registerTool\(\{\s*\n\s*name:\s*"([a-z_]+)"', src))


def _allowed_names(src: str) -> set[str]:
    """实际导出的清单须接入 SDK，不能只改导出而忘了传给 session。"""
    assert re.search(r'const allowedTools\s*=\s*registeredTools\s*;', src)
    assert re.search(r'createAgentSession\(\{[^}]*tools:\s*allowedTools', src)
    assert "setActiveToolsByName(tools)" in src
    return set(active_tools()["registered"])


def test_every_registered_tool_is_whitelisted():
    """注册了却没进白名单 = 模型看不见它，且不会有任何报错。"""
    src = _source()
    registered = _registered_names(src)
    allowed = _allowed_names(src)
    missing = registered - allowed
    assert not missing, (
        f"这些工具注册了但不在白名单里，模型会看不到：{sorted(missing)}。"
        f"把它们加进 allowedTools。"
    )


def test_whitelist_has_no_ghost_entries():
    """白名单里写了却没注册 = 启动时自检会抛错，但也该在测试里先发现。"""
    src = _source()
    ghosts = _allowed_names(src) - _registered_names(src)
    assert not ghosts, f"白名单里有不存在的工具：{sorted(ghosts)}"


def test_second_batch_tools_are_present():
    src = _source()
    for name in ("move_section", "move_block", "duplicate_block"):
        assert name in _registered_names(src), f"{name} 没有被注册"
        assert name in _allowed_names(src), f"{name} 不在白名单里"
        assert name in active_tools()["edit"] and name not in active_tools()["read"]


def test_block_tools_use_1_based_index_not_id():
    """块工具必须用序号定位，不能编造 block id。

    磁盘上的块本来就没有 id；前端那个 `blockId` 是 WeakMap 里的内存标识，
    跨请求不稳定。用 id 定位会在第二次请求时指向不存在的块。
    """
    src = _source()
    for schema_name in ("moveBlock", "duplicateBlock"):
        match = re.search(rf"{schema_name}: \{{(.*?)\n  \}},", src, re.S)
        assert match, f"找不到 {schema_name} 的 schema"
        body = match.group(1)
        assert "blockIndex" in body, f"{schema_name} 缺少 blockIndex"
        assert '"blockId"' not in body, f"{schema_name} 不该有 blockId（块没有持久 id）"


def test_proposal_tools_do_not_write_disk():
    """三个新工具和已有写工具一样，只发提案，不碰磁盘。

    判据：execute 里不能出现写文件的调用。
    """
    src = _source()
    for marker in ('name: "move_section"', 'name: "move_block"', 'name: "duplicate_block"'):
        start = src.index(marker)
        # 取到下一个工具注册为止，粗略切一段
        end = src.find("pi.registerTool({", start)
        chunk = src[start: end if end > 0 else len(src)]
        for forbidden in ("writeFile", "writeFileSync", "fs.write", "PUT /api/profiles"):
            assert forbidden not in chunk, f"{marker} 里出现了写盘动作：{forbidden}"
