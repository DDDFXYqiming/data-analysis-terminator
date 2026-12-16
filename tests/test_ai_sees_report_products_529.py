"""AI 能看见已经生成的成品（#529 的只读那一半）。

## 为什么只做这一半

issue 列了五个缺口：

| 缺口 | 能不能直接给 AI 做 |
|---|---|
| 看成品 | ✅ **能做** —— 纯读 `outputs/`，不改盘、不跑分析 |
| 跑报告 | ❌ 有副作用：起后台任务、写 `outputs/` |
| 导入数据 | ❌ 有副作用：改 ES 索引，可能覆盖/重建 |
| 改档案名 | ❌ 写磁盘 |
| 改字段 | ❌ 写磁盘，且 `PUT /api/profiles/{name}` 会整体覆盖 |

后四个按 #258 定的规矩（AI 不直接碰磁盘，只发提案等用户接受），不能塞成
「AI 自己就能跑」的工具。**看成品是纯读**，所以这一轮把它补上。

它修的是真痛点：用户问「上次跑出来的报告长什么样」「Word 出来了吗」，原来的
AI 连有没有产物都不知道，只能干瞪眼。

## 端点字段名是查出来的，不是猜的

`GET /api/reports/history` 每条：`name` / `profile` / `title` / `generated_at` /
`generated_at_source` / `formats` / `file_counts` / `has_manifest`。

`GET /api/reports/history/{name}/list` 每个文件：`rel` / `name` / `format` / `size`。

第一版把文件字段猜成 `rel_path` / `kind`，实测后发现是错的 —— 这里锁住真实字段名。
"""

from __future__ import annotations

import re
from pathlib import Path

from tests.sidecar_policy import active_tools

ROOT = Path(__file__).resolve().parents[1]
SIDECAR = ROOT / "tools" / "pi-sidecar" / "server.mjs"


def _src() -> str:
    return SIDECAR.read_text(encoding="utf-8")


def _tool_block(name: str) -> str:
    """截出某个工具注册的那一段，用来做局部断言。"""
    src = _src()
    start = src.find(f'name: "{name}"')
    assert start > 0, f"没有注册 {name}"
    nxt = src.find("pi.registerTool({", start)
    return src[start: nxt if nxt > 0 else len(src)]


# ---------------------------------------------------------------- 注册与白名单


def test_both_readonly_tools_are_registered():
    src = _src()
    assert 'name: "list_reports"' in src
    assert 'name: "list_report_files"' in src


def test_both_tools_are_in_the_allowlist():
    """漏进白名单的后果是静默消失 —— 模型礼貌地说「我没有这个能力」，还没有报错。"""
    tools = active_tools()
    for name in ("list_reports", "list_report_files"):
        assert name in tools["registered"] and name in tools["read"] and name in tools["edit"]
        for mode in ("none", "reference", "design", "extend"):
            assert name not in tools[mode]


def test_allowlist_matches_registered_tools_exactly():
    """名单和注册必须一一对应（数量与集合都比）。"""
    src = _src()
    names = re.findall(r'^\s*pi\.registerTool\(\{\s*name:\s*"([^"]+)"', src, re.M)
    registered = set(names)
    assert len(names) == len(registered) == len(re.findall(r"^\s*pi\.registerTool\(", src, re.M))
    allowed = set(active_tools()["registered"])
    assert registered == allowed, f"只在注册里：{registered - allowed}；只在白名单里：{allowed - registered}"


# ------------------------------------------------------------------ 只读性质


def test_tools_only_use_get():
    """这两个工具必须是纯读 —— 出现 apiPost 就是设计走偏了。"""
    for name in ("list_reports", "list_report_files"):
        block = _tool_block(name)
        assert "apiPost" not in block, f"{name} 不该有写操作"
        assert "apiGet" in block


def test_tools_never_touch_the_filesystem():
    for name in ("list_reports", "list_report_files"):
        block = _tool_block(name)
        for danger in ("writeFile", "mkdir", "unlink", "execSync", "spawn"):
            assert danger not in block, f"{name} 不该直接碰文件系统（{danger}）"


# ------------------------------------------------------------------ 行为正确性


def test_reports_tool_uses_the_history_endpoint_with_profile():
    block = _tool_block("list_reports")
    assert "/api/reports/history?profile=" in block
    assert "encodeURIComponent" in block, "档案名要转义"


def test_reports_tool_caps_limit():
    block = _tool_block("list_reports")
    assert "Math.min(Math.floor(raw), 20)" in block, "limit 要封顶，别让模型一次拉几百条"


def test_reports_tool_says_it_cannot_run_the_report():
    """没成品时要说明运行有副作用，只能申请用户确认，不能自行执行。"""
    block = _tool_block("list_reports")
    empty = block[block.index("if (!all.length)"):block.index("const shown =")]
    assert "没有生成过成品" in empty and "有副作用" in empty
    assert "request_operation" in empty and "申请确认" in empty
    assert "emitOp(" not in block and "apiPost(" not in block


def test_files_tool_uses_real_field_names():
    """`rel` / `format` / `size` 是实测出来的字段名，别写回 rel_path / kind。

    只查**实际读字段**的那几行 —— 注释里提「别猜成 rel_path」是有意留的
    说明，不该被这条断言误伤。
    """
    block = _tool_block("list_report_files")
    reads = [ln for ln in block.splitlines() if "f." in ln]
    joined = "\n".join(reads)
    assert "f.rel" in joined
    assert "f.format" in joined
    assert "rel_path" not in joined
    assert "f.kind" not in joined


def test_files_tool_rejects_empty_name():
    block = _tool_block("list_report_files")
    assert "缺少产物目录名" in block


def test_tools_need_a_profile():
    for name in ("list_reports", "list_report_files"):
        block = _tool_block(name)
        assert "needProfile(" in block, f"{name} 没有档案时要给出可读提示"


# --------------------------------------------------------------- 不越界（#258）


def test_no_write_tool_was_sneaked_in_for_the_other_four_gaps():
    """跑报告 / 导入数据 / 改名 / 改字段 这四件不能趁这轮塞进来。"""
    src = _src()
    registered = set(re.findall(r'pi\.registerTool\(\{\s*\n\s*name: "([a-z_]+)"', src))
    for forbidden in ("run_report", "import_data", "rename_profile", "set_fields", "update_fields"):
        assert forbidden not in registered, f"{forbidden} 有副作用，不能直接给 AI"
