from __future__ import annotations


def test_hex_validation_rejects_junk():
    from terminator.render.chart_docx import _is_hex_color

    assert _is_hex_color("#b45309")
    assert _is_hex_color("#fff")
    assert _is_hex_color("#B45309")
    assert not _is_hex_color("red")
    assert not _is_hex_color("")
    assert not _is_hex_color("#zzzzzz")
    assert not _is_hex_color("b45309")
    assert not _is_hex_color("#b4530")


def test_primary_goes_first_and_others_follow():
    from terminator.render.chart_docx import _series_palette

    got = _series_palette("#b45309", ["#94a3b8", "#f59e0b"])
    assert got == ["#b45309", "#94a3b8", "#f59e0b"]


def test_primary_is_not_duplicated_when_already_in_list():
    from terminator.render.chart_docx import _series_palette

    got = _series_palette("#94a3b8", ["#94a3b8", "#f59e0b"])
    assert got == ["#94a3b8", "#f59e0b"]


def test_empty_primary_falls_back_to_default():
    from terminator.render.chart_docx import _DEFAULT_PRIMARY, _series_palette

    assert _series_palette("", ["#94a3b8"]) == [_DEFAULT_PRIMARY, "#94a3b8"]
    assert _series_palette("不合法", ["#94a3b8"])[0] == _DEFAULT_PRIMARY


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
