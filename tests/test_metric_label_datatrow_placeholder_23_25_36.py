"""属性面板与正文输出设置的三处文案（issue #23 / #25 / #36）。

#23 「数据行」下拉的 placeholder 原来是「找不到 xxx，请选择数据行」——
     读起来像报错，用户以为自己把哪儿弄坏了。改成「当前数据里没有 xxx，换一组」。
#25 指标下拉原来是 `id · module` 拼接，小白看不懂。改成中文名（指标 title →
     模块用途 + 字段中文名 → 模块用途 → id 兜底），id 和模块名进 tooltip。
     台账页的「选指标」是同一处毛病，一起换。
#36 正文输出设置弹窗顶上那句解释长句（「各格式共用正文结构、指标和叙事…」）
     用户不会读。改成「选格式 → 添加文件 → 保存设置」三步路线；简版说明用途，问号解释保留的设置。
"""

from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
INSPECTOR = ROOT / "web" / "src" / "components" / "Inspector.tsx"
LEDGERS = ROOT / "web" / "src" / "components" / "Ledgers.tsx"
OUTPUT = ROOT / "web" / "src" / "components" / "OutputSettings.tsx"
OUTPUT_CSS = ROOT / "web" / "src" / "components" / "OutputSettings.css"
LABELS = ROOT / "web" / "src" / "metricLabels.ts"


def _read(p: Path) -> str:
    assert p.exists(), f"缺少 {p.name}"
    return p.read_text(encoding="utf-8")


def test_rows_placeholder_is_neutral() -> None:
    src = _read(INSPECTOR)
    assert "当前数据里没有 ${rowsKey}，换一组" in src, "#23 占位符要改成中性句"
    assert "找不到 ${rowsKey}，请选择数据行" not in src, "#23 旧占位符（读起来像报错）不能留"


def test_metric_select_uses_shared_label_helper() -> None:
    src = _read(INSPECTOR)
    assert "metricOptions(metrics, aliasOfField)" in src, "指标下拉要走中文名 helper"
    assert "${m.id}  ·  ${m.module}" not in src, "#25 不许再拼 id 与模块名当显示名"
    # tooltip 里仍要能看到 id / 模块名
    assert "option.data.title" in src


def test_metric_labels_helper_prefers_title_then_field_alias() -> None:
    src = _read(LABELS)
    assert "export function metricLabel(" in src
    assert "descriptions[metric.module] || aliasOf(metric.module)" in src
    assert "`${purpose} · ${fieldName}`" in src
    assert "return metric.id" in src, "取不到名字时要退回 id，不能编一个"
    assert "export function fieldAliasMap(" in src


def test_ledgers_metric_select_uses_the_same_labels() -> None:
    src = _read(LEDGERS)
    assert "metricSelectOptions(metrics)" in src
    assert "${m.id} · ${m.module}" not in src, "台账页的指标下拉同样是拼接，要一起换"


def test_metric_options_carry_field_from_profile() -> None:
    src = _read(ROOT / "web" / "src" / "useProfile.ts")
    assert 'field: typeof m.field === "string" ? m.field : undefined' in src, (
        "#25 要靠 field 区分同一模块下的多个指标，useProfile 必须把它带出来"
    )


def test_output_settings_replaces_explanatory_sentence_with_steps() -> None:
    src = _read(OUTPUT)
    assert "各格式共用正文结构、指标和叙事。保存后重新运行报告，才能预览新成品。" not in src, (
        "#36 解释长句不能直接摆在弹窗里"
    )
    steps = src.split('className="output-steps"', 1)[1].split("</p>", 1)[0]
    assert 'advanced ? "选格式 → 添加文件 → 保存设置"' in steps
    assert "选择报告用途" in steps and "保存后，下次运行生效" in steps
    assert '<HintIcon text="已有的分章文件、文件名和排版保持不变' in steps
    assert "展开高级设置" in steps
    assert ".output-steps" in _read(OUTPUT_CSS)


def test_trial_and_save_buttons_untouched() -> None:
    """这几张是文案题，动手范围要收住：按钮与禁用条件不能被动到。"""
    src = _read(OUTPUT)
    assert "disabled={!dirty || !!invalid}" in src
    assert "没有改动，改完任意一项后「保存设置」才可用" in src
