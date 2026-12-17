from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
INSPECTOR = ROOT / "web" / "src" / "components" / "Inspector.tsx"


def _read() -> str:
    return INSPECTOR.read_text(encoding="utf-8")


def test_invalid_label_is_boolean() -> None:
    src = _read()
    assert re.search(r"const invalidLabel = Boolean\(", src), "invalidLabel 必须是布尔，不能把 0 漏进 JSX"
    assert not re.search(r"const invalidLabel = rows\.length &&", src)


def test_warning_guard_is_boolean() -> None:
    src = _read()
    assert "Boolean(invalidKeys.length > 0 || invalidLabel)" in src


def test_invalid_label_message_still_present() -> None:
    src = _read()
    assert "标签字段 <code>{labelKey}</code> 不在当前行集里。" in src
    assert "数值字段 {invalidKeys.map((k) => <code key={k}>{k}</code>)} 不在当前行集里" in src
