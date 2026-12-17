from __future__ import annotations

import re
from pathlib import Path

import pytest

from tests.sidecar_policy import tool_sources

ROOT = Path(__file__).resolve().parents[1]
SERVER = ROOT / "tools" / "pi-sidecar" / "server.mjs"


def _source() -> str:
    if not SERVER.exists():
        pytest.skip("sidecar 不在这个检出里")
    return tool_sources()


def test_need_profile_helper_exists():
    src = _source()
    assert "function needProfile(doing)" in src


def test_helper_says_switching_tool_wont_help():
    src = _source()
    start = src.index("function needProfile(doing)")
    chunk = src[start: start + 1600]
    assert "换个同类工具再试也是一样的结果" in chunk


def test_helper_points_at_tools_that_do_work():
    src = _source()
    start = src.index("function needProfile(doing)")
    chunk = src[start: start + 1600]
    for tool in ("list_modules", "check_metric_plan", "preview_profile_plan"):
        assert tool in chunk, f"没有提到 {tool} —— 模型不知道还能干什么"
    assert "设计" in chunk


def test_helper_says_user_must_submit():
    src = _source()
    start = src.index("function needProfile(doing)")
    chunk = src[start: start + 1600]
    assert "新建方案" in chunk
    assert "用户" in chunk


def test_helper_marks_details():
    src = _source()
    start = src.index("function needProfile(doing)")
    chunk = src[start: start + 1600]
    assert "needsProfile: true" in chunk


def test_no_tool_still_says_bare_no_profile():
    src = _source()
    bare = re.findall(r'text:\s*"当前没有绑定 profile"', src)
    assert not bare, f"还有 {len(bare)} 处裸拒绝，模型只能靠试错补上下文"


def test_every_profile_guard_uses_the_helper():
    src = _source()
    uses = len(re.findall(r"return needProfile\(", src))
    assert uses >= 14, f"只有 {uses} 处用了 needProfile，应该覆盖全部 14 个工具"


def test_helper_receives_a_specific_action():
    src = _source()
    calls = re.findall(r'return needProfile\("([^"]*)"\)', src)
    assert calls, "没有找到带 doing 的调用"
    for doing in calls:
        assert doing.strip(), "doing 不能是空串"
        assert doing not in {"操作", "执行", "处理"}, f"doing 太空泛：{doing}"


def test_helper_is_not_used_for_other_failures():
    src = _source()
    assert "unsentOp" in src
    assert "needProfile" in src
    start = src.index("function unsentOp()")
    chunk = src[start: start + 400]
    assert "needProfile" not in chunk


def test_design_tools_do_not_require_profile():
    src = SERVER.with_name("plan-tools.mjs").read_text(encoding="utf-8")
    for name in ("check_metric_plan", "preview_profile_plan"):
        marker = f'name: "{name}"'
        assert marker in src
        start = src.index(marker)
        nxt = src.find("pi.registerTool({", start + len(marker))
        chunk = src[start: nxt if nxt > 0 else len(src)]
        assert "needProfile(" not in chunk, (
            f"{name} 在无方案时会拒绝，但它是设计阶段的关键工具"
        )
