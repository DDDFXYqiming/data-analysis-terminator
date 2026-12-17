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
    m = re.search(r"const applyDraftOp = \(op: DraftOp(?:,[^)\n]+)?\): string \| undefined => \{(.*?)\n    \};", src, re.S)
    assert m, "没找到 `applyDraftOp`（签名可能又变了，先确认）"
    return m.group(1)


def test_apply_returns_a_reason_type():
    assert _apply_fn(_read(APP))


def test_no_bare_return_left_in_apply():
    body = _apply_fn(_read(APP))
    bad = re.findall(r"^\s*if \([^\n]*\)\s*return;\s*$", body, re.M)
    bad += re.findall(r"^\s*if \([^\n]*\) \{\s*\n\s*return;\s*\n", body, re.M)
    assert not bad, (
        f"`applyDraftOp` 里还有 {len(bad)} 处「校验失败就静默 return」 —— "
        "每一处都要 `return \"…未提交\"`"
    )


def test_known_missing_params_each_explain_themselves():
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
    body = _apply_fn(_read(APP))
    assert "草稿已切换" in body


def test_blocked_carries_a_reason_not_just_a_flag():
    src = _read(CHAT)
    assert "const blocked = new Map<string, string>();" in src
    assert "blocked.set(" in src


def test_object_result_is_treated_as_refusal():
    src = _read(CHAT)
    assert re.search(r'"refusal" in operationId', src)
    assert "blocked.set(op.stepId ?? \"\", operationId.refusal)" in src
    assert not re.search(r'if \(typeof operationId === "string" && operationId\)', src), (
        "又拿字符串当拒绝判别了 —— 成功 id 也是字符串，会被误伤"
    )


def test_step_shows_its_own_reason():
    src = _read(CHAT)
    m = re.search(r"onToolStep: \(step\) => \{(.*?)\n          \},", src, re.S)
    assert m, "没找到 `onToolStep`"
    body = m.group(1)
    assert "blocked.get(step.stepId)" in body
    assert "error: refusal" in body


def test_closing_message_lists_real_reasons():
    src = _read(CHAT)
    assert "Array.from(new Set(blocked.values())).join(" in src


def test_false_still_maps_to_the_conflict_copy():
    src = _read(CHAT)
    assert 'blocked.set(op.stepId ?? "", conflict)' in src


def test_success_path_still_dispatches_receipt():
    src = _read(CHAT)
    assert 'dispatch({ type: "receipt", conversation, stepId: op.stepId, operationId })' in src
    receipt_at = src.index('dispatch({ type: "receipt"')
    refusal_at = src.index('"refusal" in operationId')
    assert refusal_at < receipt_at, "拒绝判别要在 receipt 之前（先分拒绝，剩下的进回执）"


def _propose_fns(src: str) -> dict[str, str]:
    out = {}
    for m in re.finditer(r"const (propose\w+) =[\s\S]*?\n  \};\n", src):
        out[m.group(1)] = m.group(0)
    return out


def test_propose_functions_never_return_bare():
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
