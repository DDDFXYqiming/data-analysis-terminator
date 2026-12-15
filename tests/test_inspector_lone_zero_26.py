"""属性面板里孤零零的「0」+ 箭头（issue #26）。

现象：模板块（template）的属性面板里，数据源分组下面冒出一个没头没脑的「0」，
旁边还带着分组折叠箭头的形。根因是 `invalidLabel` 是个数值表达式：

    const invalidLabel = rows.length && labelKey && !fieldOptions.some(...)

`rows.length` 为 0 时它等于 0，而 JSX 里 `{invalidLabel ? … : null}` 的 `0 ?` 走 falsy
分支没事，但 `{(invalidKeys.length > 0 || invalidLabel) && (...)}` 在 invalidKeys 为空时
会直接返回那个 0 并把它当文本渲染进组里（React 只对 `false`/`null` 不渲染，`0` 会渲染）。

改法：`invalidLabel` 套 `Boolean(...)`，外层守卫也套 `Boolean(...)`。
"""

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
    """归一为布尔后，原本的「标签字段 xxx 不在当前行集里」提示还得在。"""
    src = _read()
    assert "标签字段 <code>{labelKey}</code> 不在当前行集里。" in src
    assert "数值字段 {invalidKeys.map((k) => <code key={k}>{k}</code>)} 不在当前行集里" in src
