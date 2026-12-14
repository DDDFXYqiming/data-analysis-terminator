from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
APP = ROOT / "web" / "src" / "App.tsx"
CHAT = ROOT / "web" / "src" / "chat" / "useChat.ts"


def _read(p: Path) -> str:
    if not p.exists():
        import pytest

        pytest.skip(f"{p.name} 不在这个检出里")
    return p.read_text(encoding="utf-8")


def _apply_fn(src: str) -> str:
    m = re.search(r"const applyDraftOp = \(op: DraftOp\): string \| undefined => \{(.*?)\n    \};", src, re.S)
    assert m, "没找到 `applyDraftOp`（签名可能又变了，先确认）"
    return m.group(1)


# ------------------------------------------------------------ 不再静默


def test_apply_returns_a_reason_type():
    """返回值要能携带「为什么没提交」。"""
    src = _read(APP)
    assert "const applyDraftOp = (op: DraftOp): string | undefined =>" in src


def test_no_bare_return_left_in_apply():
    body = _apply_fn(_read(APP))
    # 「单行 if (...) return;」或「if (...) { 换行 return; }」
    bad = re.findall(r"^\s*if \([^\n]*\)\s*return;\s*$", body, re.M)
    bad += re.findall(r"^\s*if \([^\n]*\) \{\s*\n\s*return;\s*\n", body, re.M)
    assert not bad, (
        f"`applyDraftOp` 里还有 {len(bad)} 处「校验失败就静默 return」 —— "
        "每一处都要 `return \"…未提交\"`"
    )


def test_known_missing_params_each_explain_themselves():
    """几个最常见的缺参数路径，原因要指向具体缺了什么。"""
    body = _apply_fn(_read(APP))
    cases = {
        "添加块缺少目标小节": "addBlock",
        "修改块缺少目标小节": "updateBlock",
        "移动块缺少目标小节": "moveBlock",
        "新增章节缺少标题": "addChapter",
        "删除章节缺少章节 id": "deleteChapter",
        "台账建议缺少台账标识": "ledgerProposal",
    }
    for phrase, case in cases.items():
        assert phrase in body, f"`{case}` 的未提交原因不见了（期望里有「{phrase}」）"


def test_stale_draft_is_reported_too():
    """草稿切换是最容易被漏掉的一条：连 op 都没解析就已经 return 了。"""
    body = _apply_fn(_read(APP))
    assert "草稿已切换" in body


# ------------------------------------------------------- 原因能传到 UI


def test_caller_returns_the_reason():
    """调用处把原因原样交出去，而不是丢掉。"""
    src = _read(APP)
    m = re.search(r"const refusal = applyDraftOp\(op\);(.*?)return getPending\(\)\[before\]\?\.id;", src, re.S)
    assert m, "没找到 `const refusal = applyDraftOp(op)` 那段"
    chunk = m.group(0)
    assert "if (refusal)" in chunk
    # 必须包成对象：成功待审 id 也是字符串，裸字符串分不开成功与拒绝
    assert "return { refusal };" in chunk


def test_blocked_carries_a_reason_not_just_a_flag():
    src = _read(CHAT)
    assert "const blocked = new Map<string, string>();" in src
    assert "blocked.set(" in src


def test_object_result_is_treated_as_refusal():
    """回调返回 `{refusal: 原因}` = 未提交。

    **不能拿字符串区分**：成功路径返回的待审 id 本身就是字符串
    （`op-${ts}-${seq}`），`typeof === "string"` 会把每次成功提交也打成
    失败、receipt 永远发不出去 —— review 时发现的回归，测试钉住。
    """
    src = _read(CHAT)
    assert re.search(r'"refusal" in operationId', src)
    assert "blocked.set(op.stepId ?? \"\", operationId.refusal)" in src
    assert not re.search(r'if \(typeof operationId === "string" && operationId\)', src), (
        "又拿字符串当拒绝判别了 —— 成功 id 也是字符串，会被误伤"
    )


def test_step_shows_its_own_reason():
    """步骤栏用这一步自己的原因，不是统一那句。"""
    src = _read(CHAT)
    m = re.search(r"onToolStep: \(step\) => \{(.*?)\n          \},", src, re.S)
    assert m, "没找到 `onToolStep`"
    body = m.group(1)
    assert "blocked.get(step.stepId)" in body
    assert "error: refusal" in body


def test_closing_message_lists_real_reasons():
    """收尾气泡说真实原因，不是笼统的「已拦截该操作」。"""
    src = _read(CHAT)
    assert "Array.from(new Set(blocked.values())).join(" in src


# --------------------------------------------------------- 原有行为不变


def test_false_still_maps_to_the_conflict_copy():
    """返回 `false` 的老路径行为不变（模块模板引用等）。"""
    src = _read(CHAT)
    assert 'blocked.set(op.stepId ?? "", conflict)' in src


def test_success_path_still_dispatches_receipt():
    """提交成功时照常发 receipt —— 别把正常路径也当拒绝。

    成功 id 是 `op-…` 字符串；receipt 分支必须仍在、且排在拒绝判别之后
    而不是被它截胡（见 test_object_result_is_treated_as_refusal）。
    """
    src = _read(CHAT)
    assert 'dispatch({ type: "receipt", conversation, stepId: op.stepId, operationId })' in src
    receipt_at = src.index('dispatch({ type: "receipt"')
    refusal_at = src.index('"refusal" in operationId')
    assert refusal_at < receipt_at, "拒绝判别要在 receipt 之前（先分拒绝，剩下的进回执）"


# ------------------------------------------- 提案函数不再静默（#534 主场景）


def _propose_fns(src: str) -> dict[str, str]:
    out = {}
    for m in re.finditer(r"const (propose\w+) =[\s\S]*?\n  \};\n", src):
        out[m.group(1)] = m.group(0)
    return out


def test_propose_functions_never_return_bare():
    """「目标不存在 / 序号越界」不能一声不响（issue #534 原文场景）。

    applyDraftOp 只查参数在不在；id 无效时是提案函数自己拒绝 —— 那里的
    裸 `return` 就是「AI 说改好了，其实什么都没发生」的源头。
    """
    src = _read(ROOT / "web" / "src" / "useEditorStructure.tsx")
    fns = _propose_fns(src)
    assert fns, "没解析到 propose* 函数"
    bad = []
    for name, body in fns.items():
        for line in body.splitlines():
            if re.match(r"^\s*if \([^)]*\) return;\s*$", line) or re.match(r"^\s*return;\s*$", line):
                bad.append(f"{name}: {line.strip()}")
    assert not bad, "还有静默返回 —— 每一处都要 `return \"…原因\"`：\n" + "\n".join(bad)


def test_propose_reasons_name_the_target_loss():
    """原因要指向丢了什么：目标不存在 / 序号越界 / 已在原位。"""
    src = _read(ROOT / "web" / "src" / "useEditorStructure.tsx")
    for phrase in (
        "删除目标不存在",
        "找不到目标小节",
        "找不到目标章节",
        "序号",
        "越界",
        "无需移动",
    ):
        assert phrase in src, f"提案函数的未提交原因里缺「{phrase}」"


def test_apply_propagates_proposal_reasons():
    """applyDraftOp 要把提案函数的原因原样透传，不能吞掉。"""
    src = _read(APP)
    for call in (
        "return proposeDeleteChapter(",
        "return proposeDeleteSection(",
        "return proposeAddBlock(",
        "return proposeMoveSection(",
        "return proposeMoveBlock(",
        "return proposeDuplicateBlock(",
        "return proposeUpdateBlock(",
    ):
        assert call in src, f"`{call}` 不见了 —— 提案原因会被吞"
