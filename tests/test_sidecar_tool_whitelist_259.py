from __future__ import annotations

import re
from pathlib import Path

import pytest

from tests.sidecar_policy import active_tools, tool_sources

ROOT = Path(__file__).resolve().parents[1]
SERVER = ROOT / "tools" / "pi-sidecar" / "server.mjs"


def _source() -> str:
    if not SERVER.exists():
        pytest.skip("sidecar 不在这个检出里")
    return tool_sources()


def _registered_names(src: str) -> set[str]:
    return set(re.findall(r'pi\.registerTool\(\{\s*\n\s*name:\s*"([a-z_]+)"', src))


def _allowed_names() -> set[str]:
    src = SERVER.with_name("sessions.mjs").read_text(encoding="utf-8")
    assert re.search(r'const allowedTools\s*=\s*registeredTools\s*;', src)
    assert re.search(r'createAgentSession\(\{[^}]*tools:\s*allowedTools', src)
    assert "setActiveToolsByName(tools)" in SERVER.read_text(encoding="utf-8")
    return set(active_tools()["registered"])


def test_every_registered_tool_is_whitelisted():
    src = _source()
    registered = _registered_names(src)
    allowed = _allowed_names()
    missing = registered - allowed
    assert not missing, (
        f"这些工具注册了但不在白名单里，模型会看不到：{sorted(missing)}。"
        f"把它们加进 allowedTools。"
    )


def test_whitelist_has_no_ghost_entries():
    src = _source()
    ghosts = _allowed_names() - _registered_names(src)
    assert not ghosts, f"白名单里有不存在的工具：{sorted(ghosts)}"


def test_second_batch_tools_are_present():
    src = _source()
    for name in ("move_section", "move_block", "duplicate_block"):
        assert name in _registered_names(src), f"{name} 没有被注册"
        assert name in _allowed_names(), f"{name} 不在白名单里"
        assert name in active_tools()["edit"] and name not in active_tools()["read"]


def test_block_tools_use_1_based_index_not_id():
    src = _source()
    for schema_name in ("moveBlock", "duplicateBlock"):
        match = re.search(rf"{schema_name}: \{{(.*?)\n  \}},", src, re.S)
        assert match, f"找不到 {schema_name} 的 schema"
        body = match.group(1)
        assert "blockIndex" in body, f"{schema_name} 缺少 blockIndex"
        assert '"blockId"' not in body, f"{schema_name} 不该有 blockId（块没有持久 id）"


def test_proposal_tools_do_not_write_disk():
    src = _source()
    for marker in ('name: "move_section"', 'name: "move_block"', 'name: "duplicate_block"'):
        start = src.index(marker)
        end = src.find("pi.registerTool({", start)
        chunk = src[start: end if end > 0 else len(src)]
        for forbidden in ("writeFile", "writeFileSync", "fs.write", "PUT /api/profiles"):
            assert forbidden not in chunk, f"{marker} 里出现了写盘动作：{forbidden}"
