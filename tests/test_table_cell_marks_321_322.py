from types import SimpleNamespace

from terminator.render.md_to_html import _md_to_html
from terminator.render.table_cell_marks import cell_mark, mark_legend, mark_rule
from terminator.render.table_section import render_table_section


def _ranges():
    return {
        "mode": "ranges",
        "cuts": [{"at": 60, "equal": "upper"}, {"at": 80, "equal": "upper"}],
        "levels": [{"label": "提醒", "tone": "bad"}, {"label": "关注", "tone": "neutral"}, {"label": "达标", "tone": "good"}],
    }


def _direction(good):
    return {"mode": "direction", "good": good, "tolerance": 0.1}


def test_ranges_have_exclusive_boundary_ownership_and_reject_overlaps():
    config = _ranges()
    assert [cell_mark(n, mark_rule(config)) for n in (59, 60, 79.99, 80, None)] == [
        ("提醒", "bad", False), ("关注", "neutral", False), ("关注", "neutral", False),
        ("达标", "good", False), None,
    ]
    config["cuts"][1]["equal"] = "lower"
    assert cell_mark(80, mark_rule(config)) == ("关注", "neutral", False)
    assert "[60, 80] 关注" in mark_legend(config)
    config["cuts"][1]["at"] = 60
    assert mark_rule(config) is None


def test_direction_uses_raw_numbers_without_guessing_a_missing_baseline():
    sales, complaints = (_direction(x) for x in ("up", "down"))
    assert [cell_mark(-5, r)[0] for r in (sales, complaints)] == ["↓ 不利", "↓ 改善"]
    assert [cell_mark(5, r)[0] for r in (sales, complaints)] == ["↑ 改善", "↑ 不利"]
    assert [cell_mark(x, sales)[0] for x in (0, 0.05, 0.1, 0.101, None, "", False)] == [
        "→ 零变化", "→ 持平", "→ 持平", "↑ 改善", "无可比值", "无可比值", "无可比值",
    ]
    assert cell_mark(-5, _direction("none")) == ("↓ 下降", "neutral", False)
    assert mark_rule({**sales, "tolerance": "-1"}) is None


def test_exports_keep_numeric_text_and_legacy_thresholds_while_html_styles_opt_in():
    config = _ranges()
    config["levels"][0]["label"] = "<em>提醒</em>"
    data = {"score": 59, "change": -5, "same": 0.05, "empty": None}
    columns = [
        {"key": "score", "cell_mark": config, "data_bar": {"mode": "auto"}},
        {"key": "change", "cell_mark": _direction("up")},
        {"key": "same", "cell_mark": _direction("down")},
        {"key": "empty", "cell_mark": _direction("up")},
        {"key": "score", "threshold": 60, "threshold_text": "旧阈值低", "cell_mark": config},
    ]
    def rendered(target):
        return render_table_section(
            {"order": {"items": [data]}}, {}, SimpleNamespace(id="demo", title="表"),
            {"sections": {"demo": {"blocks": [{"type": "table", "metric": "order", "columns": columns}]}},
             "_output_target": target},
        )

    html = _md_to_html(rendered("html"))
    assert "data-bar-fill" in html and "data-mark is-bad" in html
    assert "&lt;em&gt;提醒&lt;/em&gt;" in html and "<em>提醒</em>" not in html
    assert "-5<span" in html and "↓ 不利" in html and "+0.05<span" in html
    assert "无可比值" in html and "旧阈值低" in html and "[表格展示]" not in html
    for target in ("docx", "markdown"):
        value = rendered(target)
        assert "-5（↓ 不利）" in value and "+0.05（→ 持平）" in value and "—（无可比值）" in value
        assert "旧阈值低" in value and "[表格展示]" not in value and "持平容差" in value
        if target == "markdown":
            assert "&lt;em&gt;提醒&lt;/em&gt;" in value and "<em>提醒</em>" not in value
