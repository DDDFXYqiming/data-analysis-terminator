from __future__ import annotations

from tests.sidecar_policy import active_tools, tool_sources


def _src() -> str:
    return tool_sources()


def _tool_block(name: str) -> str:
    src = _src()
    start = src.find(f'name: "{name}"')
    assert start > 0, f"没有注册 {name}"
    nxt = src.find("pi.registerTool({", start)
    return src[start: nxt if nxt > 0 else len(src)]


def test_both_tools_are_in_the_allowlist():
    tools = active_tools()
    for name in ("list_reports", "list_report_files"):
        assert name in tools["registered"] and name in tools["read"] and name in tools["edit"]
        for mode in ("none", "reference", "design", "extend"):
            assert name not in tools[mode]


def test_design_tools_require_an_active_card_client():
    policies = active_tools()
    cards = {"read_design_guide", "ask_design_question"}
    assert cards <= set(policies["cards"])
    for mode in ("edit", "read", "reference", "design", "extend", "none"):
        assert cards.isdisjoint(policies[mode])


def test_tools_only_use_get():
    for name in ("list_reports", "list_report_files"):
        block = _tool_block(name)
        assert "apiPost" not in block, f"{name} 不该有写操作"
        assert "await get(" in block


def test_tools_never_touch_the_filesystem():
    for name in ("list_reports", "list_report_files"):
        block = _tool_block(name)
        for danger in ("writeFile", "mkdir", "unlink", "execSync", "spawn"):
            assert danger not in block, f"{name} 不该直接碰文件系统（{danger}）"


def test_reports_tool_uses_the_history_endpoint_with_profile():
    block = _tool_block("list_reports")
    assert "/api/reports/history?profile=" in block
    assert "encodeURIComponent" in block, "档案名要转义"


def test_reports_tool_caps_limit():
    block = _tool_block("list_reports")
    assert "Math.min(Math.floor(raw), 20)" in block, "limit 要封顶，别让模型一次拉几百条"


def test_reports_tool_says_it_cannot_run_the_report():
    block = _tool_block("list_reports")
    empty = block[block.index("if (!all.length)"):block.index("const shown =")]
    assert "没有生成过成品" in empty and "有副作用" in empty
    assert "request_operation" in empty and "申请确认" in empty
    assert "emitOp(" not in block and "apiPost(" not in block


def test_files_tool_uses_real_field_names():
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


def test_no_write_tool_was_sneaked_in_for_the_other_four_gaps():
    registered = set(active_tools()["registered"])
    for forbidden in ("run_report", "import_data", "rename_profile", "set_fields", "update_fields"):
        assert forbidden not in registered, f"{forbidden} 有副作用，不能直接给 AI"
