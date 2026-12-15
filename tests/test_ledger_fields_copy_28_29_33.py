"""数据结构页与台账页的文案和小白可见性问题（issue #28 / #29 / #33）。

#33 数据结构页：
- 「必填字段不能配默认值：会把缺失悄悄补上，掩盖源数据不全」这句长解释原来是
  默认值输入框的 title（悬停才见），要求是短标签为主、长解释收进问号。
- 表头「不许空」「示例（仅说明用）」是术语/长标签，改成「不能为空」「示例」。
- 必填输入框被禁用时的占位符由「必填项不可设」保持简短；空占位符改「举例」。
- aria-label 保留「是否必填」「是否禁止空单元格」给读屏。

#28 台账：
- 「台账键名」是配置里的内部标识，原来让人手填。改为自动生成的只读标签，
  只有点「改名」才就地出现输入框（Enter/失焦提交，Esc 取消；空名/重名拒绝）。
- 「数据组，如 items」是内部概念，改成「数据来源」+ 简短占位「如 items」，
  长解释进 title。
- 列键「如 count」「如 借阅量」等提示同步收敛。

#29 台账列定义：
- 新增 ledgerLabels.ts 的键→中文默认名表（count→数量、share_pct→占比(%)…），
  勾选字段时用它当显示名称，未填时占位显示「默认 数量」。
- 不认识键原样回退，不编名字。
- 保存时 label 为空回退到 columnLabelFor(key)，不再回退成 count 这种键名。
"""

from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FIELDS = ROOT / "web" / "src" / "components" / "FieldsTab.tsx"
LEDGERS = ROOT / "web" / "src" / "components" / "Ledgers.tsx"
LEDGER_FIELDS = ROOT / "web" / "src" / "components" / "LedgerFields.tsx"
LEDGER_LABELS = ROOT / "web" / "src" / "ledgerLabels.ts"


def _read(p: Path) -> str:
    assert p.exists(), f"缺少 {p.name}"
    return p.read_text(encoding="utf-8")


# ---------------------------------------------------------------- #33 字段表


def test_no_long_sentence_as_input_title() -> None:
    src = _read(FIELDS)
    assert "必填字段不能配默认值：会把缺失悄悄补上，掩盖源数据不全" not in src, (
        "#33 长句不能当默认值输入框的 title"
    )
    assert "必填项不能配默认值" in src, "要求是短标签"


def test_long_explanation_lives_in_hint_icon() -> None:
    src = _read(FIELDS)
    assert "<HintIcon" in src
    assert "掩盖源数据不全" in src, "长解释不能丢，要收进问号"
    assert "placement=\"bottom\"" in src


def test_terminology_and_long_labels_are_human() -> None:
    src = _read(FIELDS)
    assert "不许空" not in src, "「不许空」是术语，改成「不能为空」"
    assert "不能为空" in src
    assert "示例（仅说明用）" not in src, "「仅说明用」收进 title"
    assert 'title="只用于说明这一列大概长什么样，永远不会写进数据"' in src


def test_short_placeholders() -> None:
    src = _read(FIELDS)
    assert 'placeholder="举例"' in src, "示例列占位符要短"
    assert 'placeholder="仅说明用"' not in src
    assert 'placeholder={row.required ? "必填项不可设" : "留空不补"}' in src


def test_required_checkbox_says_what_it_means() -> None:
    src = _read(FIELDS)
    assert "必须有此列" in src
    assert "单元格非空" in src
    assert "检查表头" in src
    assert "检查内容" in src


# ---------------------------------------------------------------- #28 台账


def test_ledger_key_is_auto_not_typed() -> None:
    src = _read(LEDGERS)
    assert 'placeholder="台账键名"' not in src, "#28 台账键名不能再让人手填"
    assert "ledger-key-label" in src, "自动生成的台账名以只读标签显示"
    assert "改台账名" in src, "需要时仍可手动改名"
    assert "commitRename" in src
    assert "setRenaming" in src
    assert "台账名" in src


def test_rows_field_uses_plain_words() -> None:
    src = _read(LEDGERS)
    assert "数据组，如 items" not in src, "#28 「数据组」是内部概念"
    assert "数据来源" in src
    assert 'placeholder="如 items"' in src


def test_rename_does_not_use_window_prompt() -> None:
    src = _read(LEDGERS)
    assert "window.prompt" not in src, "改名要就地输入框，不弹原生 prompt"


# ---------------------------------------------------------------- #29 列中文名


def test_column_key_cn_map_exists() -> None:
    src = _read(LEDGER_LABELS)
    assert "export const COLUMN_KEY_LABELS" in src
    for key, label in (
        ("key", "名称"),
        ("count", "数量"),
        ("share_pct", "占比(%)"),
        ("mom_pct", "环比(%)"),
        ("month", "月份"),
    ):
        assert f'{key}: "{label}"' in src


def test_unknown_key_falls_back_to_itself() -> None:
    src = _read(LEDGER_LABELS)
    assert "COLUMN_KEY_LABELS[trimmed] ?? fallback ?? trimmed" in src, (
        "不认识的键要原样回退，不能编名字"
    )


def test_checking_a_field_uses_cn_label() -> None:
    src = _read(LEDGER_FIELDS)
    assert "columnLabelFor(key)" in src
    assert "{ key, label: columnLabelFor(key), options: {} }" in src
    assert "ledger-key-cn" in src


def test_empty_label_falls_back_to_cn_not_key() -> None:
    src = _read(LEDGERS)
    assert "label: column.label.trim() || columnLabelFor(column.key)" in src
    assert "label: column.label.trim() || column.key.trim()" not in src


def test_label_placeholder_shows_cn_default() -> None:
    src = _read(LEDGERS)
    assert "默认 ${COLUMN_KEY_LABELS[c.key.trim()]}" in src


def test_css_classes_defined() -> None:
    css = _read(ROOT / "web" / "src" / "index.css")
    for cls in (".ledger-key-label", ".ledger-key-cn"):
        assert cls in css, f"{cls} 必须在 index.css 里有样式"
