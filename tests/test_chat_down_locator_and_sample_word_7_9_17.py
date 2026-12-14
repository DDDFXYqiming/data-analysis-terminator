"""对话服务没启动的提示、接受 AI 改动后的落点、假数据的统一说法（#7 / #9 / #17）。

## #7 —— 气泡里糊了一行终端命令

sidecar 没起时后端直接回：

    「对话服务没启动。启动它：cd tools/pi-sidecar && node server.mjs」

这句话落在**对话气泡**里。看它的人不懂什么是 tools/pi-sidecar，也没有终端。
改成说人话（AI 对话服务没有启动 + 该做什么），具体命令留在 docs/interfaces.md。

## #9 —— 点了「接受」画面纹丝不动

待审提案在画布上方，改的目标可能在另一个小节。接受后不切节、不滚动、
不高亮 —— 用户停在原地以为没生效。改法：

- 接受成功后从 PendingChange 的 kind + targetId 算出落脚点（`locateOf`）
- App 的 effect：切小节 → rAF 等新小节画出来 → scrollIntoView → 短暂高亮
- `.locate-flash` 1.6 秒后自动淡掉（reduced-motion 下不跑动画但保留底色）

## #17 —— 同一个「假数据」四个词

示意 / 样本 / 示例 / mock 混用。统一到**示例**（块上那个 badge 本来就是
「示例」，文档口径也是「示例数据」）。「样本量」那种真的在说抽样量的词
不属于这个概念，不动。
"""

from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
APP = ROOT / "src" / "terminator" / "api" / "app.py"
STRUCT = ROOT / "web" / "src" / "useEditorStructure.tsx"
APP_TSX = ROOT / "web" / "src" / "App.tsx"
CSS = ROOT / "web" / "src" / "index.css"
LEDGERS = ROOT / "web" / "src" / "components" / "Ledgers.tsx"
LEDGER_FIELDS = ROOT / "web" / "src" / "components" / "LedgerFields.tsx"


def _read(p: Path) -> str:
    assert p.exists(), f"缺少 {p.name}"
    return p.read_text(encoding="utf-8")


# ---------------------------------------------------------------- #7

def test_sidecar_down_message_does_not_leak_shell_command() -> None:
    """气泡里的文案不许再出现终端命令。

    注释里可以引用旧文案（那是解释为什么改），所以先剥掉注释行再查。
    """
    code = "\n".join(
        line for line in _read(APP).splitlines() if not line.lstrip().startswith("#")
    )
    assert "cd tools/pi-sidecar && node server.mjs" not in code, (
        "对话服务没启动的文案还贴着一行终端命令 —— 看界面的人既不知道那个目录，也没有终端"
    )
    assert "node server.mjs" not in code


def test_sidecar_down_message_exists_for_both_paths() -> None:
    """非流式和流式两条路都要有这条文案，且说人话。"""
    src = _read(APP)
    assert "_SIDECAR_DOWN_HINT" in src
    assert "AI 对话服务没有启动，暂时不能对话" in src
    # 两处 ConnectError 都得用这个常量（不能一边改了一边没改）
    assert src.count("_SIDECAR_DOWN_HINT") >= 3, (
        "常量定义 1 处 + /api/chat 和 /api/chat/stream 各 1 处引用"
    )


# ---------------------------------------------------------------- #9

def test_locate_target_derives_from_pending_change() -> None:
    """从待审项推出落脚点：块类看 `${sectionId}:${index}`，加块看 sectionId。"""
    src = _read(STRUCT)
    assert "export function locateOf(" in src
    assert "updateBlock" in src and "moveBlock" in src and "duplicateBlock" in src
    assert "addBlock" in src
    assert 'lastIndexOf(":")' in src, "块类 targetId 是 sectionId:index，要从最后一个冒号切"


def test_accept_goes_through_locate_helper() -> None:
    """accept 成功后要把落脚点写进 locateSignal，而不是只 restore 草稿。"""
    src = _read(STRUCT)
    assert "acceptWithLocate" in src
    assert "setLocateSignal" in src
    assert "locateSignal" in src, "要作为返回值暴露给 App"
    # 接受前要先把 pending 取出来（accept 之后队列里就没有了）
    assert "draftOps.getPending()" in src


def test_accept_still_passes_destructive_gate() -> None:
    """#535 的删除确认闸不能被这次改动绕过。"""
    import re

    src = _read(STRUCT)
    assert re.search(r"acceptChange: \(id: string\) =>\s*confirmDestructive", src)
    assert re.search(r"acceptTurn: \(turnNo: number\) =>\s*confirmDestructive", src)


def test_app_scrolls_to_and_flashes_the_landing_block() -> None:
    """App 收到定位信号后：切小节 → 滚过去 → 短暂高亮。"""
    src = _read(APP_TSX)
    assert "locateSignal" in src
    assert "locateFlash" in src
    assert 'dispatch({ type: "section", id: sectionId })' in src
    assert "scrollIntoView" in src
    assert "requestAnimationFrame" in src, "要等新小节画出来再滚"
    assert "locate-flash" in src, "块卡片要带上高亮 class"
    assert "window.setTimeout" in src, "高亮要自己淡掉，不能一直挂着"


def test_locate_flash_css_auto_fades() -> None:
    """高亮动画必须在有限时间内结束。"""
    css = _read(CSS)
    assert ".block-card.locate-flash" in css
    assert "block-locate-flash" in css
    assert "prefers-reduced-motion" in css, "减少动效的用户不能被动画晃到"
    assert "1.6s" in css


# ---------------------------------------------------------------- #17

def test_ledger_mock_tag_says_sample_data() -> None:
    """台账试跑时的假数据标签：mock 数据 → 示例数据。"""
    assert "mock 数据" not in _read(LEDGERS)
    assert "示例数据" in _read(LEDGERS)


def test_ledger_field_mock_tag_says_sample_fields() -> None:
    """台账字段发现时的假字段标签：样例字段 → 示例字段。"""
    assert "样例字段" not in _read(LEDGER_FIELDS)
    assert "示例字段" in _read(LEDGER_FIELDS)


def test_fallback_note_says_sample_data() -> None:
    """后端回退说明也用同一个词。"""
    src = _read(APP)
    assert "以下为 mock 数据" not in src
    assert "以下为示例数据" in src
