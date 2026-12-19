import re
from pathlib import Path
from types import SimpleNamespace

from PIL import Image

from terminator.render.chart_docx import render_metric_chart
from terminator.render.chart_marks import decode, decoration, encode, points
from terminator.render.table_section import render_table_section


def sample():
    data = {"items": [{"key": "甲", "count": 2}, {"key": "乙", "count": "1"}, {"key": "未获", "count": None}]}
    block = {"type": "chart", "chart_type": "line", "metric": "orders", "rows": "items", "label": "key",
             "value": "count", "title": "渠道量", "chart_axes": {"category": "渠道", "value": "总量", "unit": "件"},
             "chart_annotation": {"binding": ["orders", "items", "key", "count"],
                                  "points": [{"label": "乙", "note": "手工核对 | <提示>"}, {"label": "未获", "note": "无值"}]}}
    return block, data


def test_mark_tied_to_exact_series_and_finite_visible_category():
    block, data = sample()
    args = ("items", "key", "count", "line")
    payload, marks = decoration(block, {}, data, *args, 0)
    assert marks == [("乙", 1, "手工核对 | <提示>")]
    assert decode(encode(payload)) == (payload["axes"], [("乙", 1)])
    assert decoration(block, {}, data, *args, 1)[1] == []
    assert decoration(block, {"value_order": "asc"}, data, *args, 1)[1] == marks
    assert decoration({**block, "metric": "different"}, {}, data, *args, 0)[1] == []
    assert decoration(block, {"series_field": "subgroup"}, data, *args, 0) == ({}, [])
    assert points([{"key": "甲", "count": True}, {"key": "甲", "count": "2"},
                   {"key": "甲", "count": 0}, {"key": "乙", "count": float("inf")}], "key", "count", 0, None) == {"甲": 2}


def test_all_captions_have_plain_fallback_and_real_scatter_marker(tmp_path):
    block, data = sample()
    raw = {"source": {"orders": data}}
    report = {"metric_results": {"orders": data}, "raw": raw}
    for shape in ("line", "bar", "barh"):
        config = {"sections": {"s": {"blocks": [{**block, "chart_type": shape}]}},
                  "_output_target": "docx"}
        text = render_table_section(report, {}, SimpleNamespace(id="s", title="标注"), config)
        assert "标记 1 · 乙：手工核对 ｜ &lt;提示&gt;" in text
        assert "未获" not in text
        spec = re.search(r"^\[图表\] (.+)$", text, re.MULTILINE)[1]
        assert "point_decoration=" in spec
        path, title = render_metric_chart(spec, raw, tmp_path)
        assert title == "渠道量"
        with Image.open(Path(path)) as picture:
            image = picture.convert("RGB")
            counts = image.getcolors(image.width * image.height)
        assert sum(n for n, rgb in counts if rgb == (162, 29, 69)) > 10
