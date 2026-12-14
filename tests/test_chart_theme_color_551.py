from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CHART = ROOT / "src" / "terminator" / "render" / "chart_docx.py"
DOCX = ROOT / "src" / "terminator" / "render" / "docx_report.py"
HTML = ROOT / "src" / "terminator" / "render" / "html_report.py"
TS = ROOT / "web" / "src" / "components" / "BlockRenderer.tsx"


def _read(p: Path) -> str:
    if not p.exists():
        import pytest

        pytest.skip(f"{p.name} 不在这个检出里")
    return p.read_text(encoding="utf-8")


# ------------------------------------------------------------------ 取色函数


def test_hex_validation_rejects_junk():
    """不合法颜色不能塞进 matplotlib。"""
    import sys

    sys.path.insert(0, str(ROOT / "src"))
    from terminator.render.chart_docx import _is_hex_color

    assert _is_hex_color("#b45309")
    assert _is_hex_color("#fff")
    assert _is_hex_color("#B45309")
    assert not _is_hex_color("red")
    assert not _is_hex_color("")
    assert not _is_hex_color("#zzzzzz")
    assert not _is_hex_color("b45309")  # 少 #
    assert not _is_hex_color("#b4530")  # 5 位


def test_primary_goes_first_and_others_follow():
    import sys

    sys.path.insert(0, str(ROOT / "src"))
    from terminator.render.chart_docx import _series_palette

    got = _series_palette("#b45309", ["#94a3b8", "#f59e0b"])
    assert got == ["#b45309", "#94a3b8", "#f59e0b"]


def test_primary_is_not_duplicated_when_already_in_list():
    """主色本来就在阶梯里时不能出现两次（否则两条序列同色）。"""
    import sys

    sys.path.insert(0, str(ROOT / "src"))
    from terminator.render.chart_docx import _series_palette

    got = _series_palette("#94a3b8", ["#94a3b8", "#f59e0b"])
    assert got == ["#94a3b8", "#f59e0b"]


def test_empty_primary_falls_back_to_default():
    import sys

    sys.path.insert(0, str(ROOT / "src"))
    from terminator.render.chart_docx import _DEFAULT_PRIMARY, _series_palette

    assert _series_palette("", ["#94a3b8"]) == [_DEFAULT_PRIMARY, "#94a3b8"]
    assert _series_palette("不合法", ["#94a3b8"])[0] == _DEFAULT_PRIMARY


def test_default_matches_html_and_canvas():
    """默认主色要和 HTML、画布同一个值 —— 三处产出一份报告。"""
    import sys

    sys.path.insert(0, str(ROOT / "src"))
    from terminator.render.chart_docx import _DEFAULT_PRIMARY

    html = _read(HTML)
    assert f'"{_DEFAULT_PRIMARY}"' in html, (
        f"`html_report.py` 的默认主色不再是 {_DEFAULT_PRIMARY}，两处要一起改"
    )


# ------------------------------------------------------- 不再有写死的主色


def test_no_hardcoded_primary_left():
    src = _read(CHART)
    body = src.split("def _series_palette", 1)[1]
    # 从 `_series_palette` 之后不该再出现裸的 #2563eb 列表字面量
    hardcoded = re.findall(r'\[\s*"#2563eb"', body)
    assert not hardcoded, (
        f"`_series_palette` 之后还有 {len(hardcoded)} 处写死的主色 —— "
        "应该走 `_series_palette(primary, [...])`"
    )


def test_all_four_charts_use_the_palette_helper():
    """pie / line / bar / area 四个图都要走同一个取色函数。"""
    src = _read(CHART)
    assert src.count("_series_palette(primary,") >= 4, (
        "四个绘图函数（pie/line/bar/area）都该用 _series_palette(primary, ...)"
    )


def test_anomaly_red_is_not_themed():
    """异常点的红是**语义色**，不该跟着主题色走。

    修法只换调色板第一位；`#e11d48` 那些是「这是异常」的信号，刷成主题色
    就丢掉含义了。
    """
    src = _read(CHART)
    assert '"#e11d48"' in src
    # 异常点绘制仍然是写死的红
    assert 'color="#e11d48"' in src


# ------------------------------------------------------------ 参数透传链


def test_render_metric_chart_accepts_color():
    src = _read(CHART)
    assert re.search(r"def render_metric_chart\([^)]*primary_color", src, re.S)
    assert re.search(r"def chart_for_placeholder\([^)]*primary_color", src, re.S)


def test_block_color_wins_over_theme():
    src = _read(CHART)
    m = re.search(r"block_color = options\.get\(\"color\", \"\"\)(.*?)primary = ", src, re.S)
    assert m, "没找到块级 color 的取值逻辑"
    chunk = src[m.start(): m.start() + 400]
    assert "_is_hex_color(block_color)" in chunk
    assert "else primary_color" in chunk


def test_docx_passes_theme_color_down(tmp_path, monkeypatch):
    from terminator.render import docx_report
    from terminator.render.blocks import ChartPlaceholder

    received = []
    def render(text, raw, chart_dir, color, defaults):
        received.append((color, defaults))
        return str(chart_dir / "plot.png"), "占比"

    monkeypatch.setattr(docx_report, "chart_for_placeholder", render)
    primary = docx_report._theme_primary({"render": {"theme": {"primary_color": "#abc"}}})
    defaults = {"pie": {"unit": "册"}}
    docx_report._blocks_with_charts(
        [ChartPlaceholder(text="[图表] books|rows|key|value|pie")], {}, tmp_path, True,
        primary_color=primary, chart_defaults=defaults,
    )
    assert received == [("#abc", defaults)]


def test_html_passes_theme_color_down(tmp_path, monkeypatch):
    from terminator.render import chart_docx, html_report

    received = []
    def render(text, raw, chart_dir, color, defaults):
        received.append((color, defaults))
        plot = chart_dir / "plot.png"
        plot.write_bytes(b"plot")
        return str(plot), "占比"

    monkeypatch.setattr(chart_docx, "render_metric_chart", render)
    primary = html_report._theme_primary({"render": {"theme": {"primary_color": "#abc"}}})
    defaults = {"pie": {"unit": "册"}}
    html = html_report._embed_metric_charts(
        '<div class="chart-placeholder">[图表] books|rows|key|value|pie</div>', {}, tmp_path, primary, defaults,
    )
    assert "data:image/png;base64," in html
    assert received == [("#abc", defaults)]


def test_theme_primary_reads_render_theme():
    """读 `profile["render"]["theme"]["primary_color"]`，读不到返回空串不猜。"""
    for path in (DOCX, HTML):
        src = _read(path)
        m = re.search(r"def _theme_primary\(profile: dict\) -> str:(.*?)\n\ndef ", src, re.S)
        assert m, f"{path.name} 里没找到 `_theme_primary`"
        body = m.group(1)
        assert '"render"' in body
        assert '"theme"' in body
        assert "primary_color" in body


# -------------------------------------------------------------- 画布侧


def test_canvas_reads_block_color_first():
    """画布也要块级优先，否则编辑器里看到的和成品不一致。"""
    src = _read(TS)
    m = re.search(r'const blockColor = (.*?)\n', src)
    assert m, "没找到画布的块级取色"
    after = src[m.end(): m.end() + 400]
    assert "blockColor || theme?.primary_color" in after, (
        "画布取色顺序要 `blockColor || theme?.primary_color || SERIES[0]` —— "
        "和 Word/HTML 三处必须是同一个顺序"
    )


def test_soft_color_follows_the_resolved_primary():
    src = _read(TS)
    m = re.search(r"const primarySoft = \(\(\) => \{(.*?)\}\)\(\);", src, re.S)
    assert m, "没找到 `primarySoft` 计算"
    body = m.group(1)
    assert "if (!primary)" in body or "if (!primary " in body
    assert "theme.primary_color" not in body, (
        "`primarySoft` 不该再直接读 `theme.primary_color` —— 它要学会用块级色"
    )
