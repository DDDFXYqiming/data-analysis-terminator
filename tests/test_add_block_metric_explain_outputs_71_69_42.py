"""添加块入口收敛、新建指标弹窗解释、输出格式未配置的文案（#71 / #69 / #42）。

## #71 —— 画布上三个「添加块」

原来同时有：小节标题旁的「＋ 添加块」按钮、画布底部的「+ 添加块」、右栏第三个
「添加块」标签。issue 主人给的修正方向是：底部那个带画布上下文，保留为主入口；
小节旁改成轻量加号图标；右栏标签去掉，右栏只留属性/对话。

picker 面板本身没删 —— 它还是选块的界面，只是不再从右栏常驻标签进，
从小节旁的加号或底部入口打开。

## #69 —— 新建指标弹窗上来就是「模块」「指标 ID」

补了顶部一句大白话、两个 ? 气泡、以及两个按钮的 tooltip。
底部那行「N 个模块参数可用表单填写。另有 M 个暂不支持…」收进 ? 气泡。

## #42 —— 输出格式没配时显示「未配置」，像报错

改成「按当前配置不生成文件（只跑数，不写 Markdown / HTML / Word）」+「去配置输出格式」入口，
点了直接打开正文输出设置弹窗。
"""

from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
APP = ROOT / "web" / "src" / "App.tsx"
METRIC = ROOT / "web" / "src" / "components" / "MetricCreator.tsx"
RUN_CONFIRM = ROOT / "web" / "src" / "components" / "RunConfirmModal.tsx"
OUTPUT_SETTINGS = ROOT / "web" / "src" / "components" / "OutputSettings.tsx"
PICKER_CSS = ROOT / "web" / "src" / "components" / "BlockPicker.css"
CSS = ROOT / "web" / "src" / "index.css"


def _read(p: Path) -> str:
    assert p.exists(), f"缺少 {p.name}"
    return p.read_text(encoding="utf-8")


# ---------------------------------------------------------------- #71


def test_right_panel_no_longer_offers_an_add_block_tab() -> None:
    """右栏常驻标签只剩属性和对话。"""
    src = _read(APP)
    start = src.find("const rightTabs = useMemo<RightPanelTab[]>")
    assert start > 0
    end = src.find(");", src.find("[]", start))
    block = src[start:end]
    assert 'key: "picker"' not in block, (
        "右栏标签里又把「添加块」加回来了 —— #71 的决定是右栏只留属性/对话"
    )
    assert 'key: "inspector"' in block and 'key: "chat"' in block


def test_section_heading_plus_is_icon_only() -> None:
    """小节标题旁是轻量加号图标，不是带文字的按钮。"""
    src = _read(APP)
    i = src.find('aria-label="在本节添加块"')
    assert i > 0, "小节标题旁的添加块入口不见了"
    chunk = src[max(0, i - 600):i + 200]
    assert "icon={<PlusOutlined />}" in chunk, "加号要改成图标按钮"
    assert "＋ 添加块" not in chunk, "加号按钮里不该再有「＋ 添加块」文字"
    assert 'type="text"' in chunk, "图标按钮用 text 样式，别做成实心按钮"


def test_canvas_bottom_entry_stays_as_the_main_one() -> None:
    """底部「+ 添加块」是主入口，不能被一起删掉。"""
    src = _read(APP)
    assert ".add-block-row" in src or 'className="add-btn"' in src
    i = src.find("+ 添加块")
    assert i > 0, "画布底部的「+ 添加块」不见了 —— 它是 #71 保留的主入口"


def test_picker_panel_is_still_reachable() -> None:
    """picker 面板本身还在，并仍能从画布侧打开。"""
    src = _read(APP)
    assert 'layout.right === "picker"' in src
    assert src.count('onRightTabChange("picker")') >= 1 or 'panel: "picker"' in src


# ---------------------------------------------------------------- #69


def test_metric_dialog_opens_with_a_plain_language_intro() -> None:
    src = _read(METRIC)
    assert "指标就是一个分析问题的答案" in src, "弹窗顶部缺一句大白话说明"
    assert 'className="metric-intro"' in src
    assert ".metric-intro" in _read(PICKER_CSS), "顶部说明要有自己的样式"


def test_module_and_id_have_hint_icons() -> None:
    src = _read(METRIC)
    assert "选一种计算方法的模板" in src, "「模块」缺 ? 气泡"
    assert "给这个指标起个内部名字" in src, "「指标 ID」缺 ? 气泡"
    # 两处都用 HintIcon（全仓统一的 ? 图标组件）
    labels = src[src.find('<label htmlFor="metric-module">'):]
    assert "<HintIcon" in labels[:600]
    id_label = src[src.find('<label htmlFor="metric-id">'):]
    assert "<HintIcon" in id_label[:400]


def test_trial_and_save_buttons_explain_themselves() -> None:
    src = _read(METRIC)
    assert "先算一遍看看结果对不对，不会保存" in src
    assert "保存后可以放到报告的图表或表格里" in src
    # disabled 状态下 antd Tooltip 不触发，外面要包 span
    i = src.find("先算一遍看看结果对不对")
    chunk = src[i:i + 500]
    assert "<span>" in chunk, "Tooltip 里要包一层 span，禁用时 tooltip 才能触发"
    assert "</Tooltip>" in chunk


def test_technical_footer_line_moved_into_a_hint() -> None:
    """底部那行技术味的数字说明收进气泡。"""
    src = _read(METRIC)
    assert "在「模块库」里引用到对话" in src
    # 只在 HintIcon 的 text 里出现，不再直接铺在外面
    note_start = src.find('<p className="metric-note">')
    note_end = src.find("</p>", note_start)
    note = src[note_start:note_end]
    assert "个模块参数可用表单填写" not in note, "技术味的原句还留在正文里"
    assert "种算法可以直接在这里配置" in note


# ---------------------------------------------------------------- #42


def test_empty_outputs_reads_as_a_choice_not_an_error() -> None:
    src = _read(RUN_CONFIRM)
    assert '"未配置"' not in src, "「未配置」看着像报错，已经换成说明句"
    assert "按当前配置不生成文件" in src
    assert "去配置输出格式" in src, "要给出改配置的入口"


def test_empty_outputs_wired_to_output_settings() -> None:
    modal = _read(RUN_CONFIRM)
    assert "onOpenOutputSettings" in modal, "确认窗要能调起输出设置"
    app = _read(APP)
    assert "onOpenOutputSettings={() =>" in app
    assert "outputSettingsSignal" in app
    settings = _read(OUTPUT_SETTINGS)
    assert "openSignal" in settings, "输出设置要接受外部打开信号"
    assert "handledSignal" in settings


def test_empty_outputs_has_its_own_style() -> None:
    css = _read(CSS)
    assert ".run-confirm-empty-outputs" in css
