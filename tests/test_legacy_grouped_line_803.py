from pathlib import Path
from types import SimpleNamespace

from PIL import Image

from terminator.render import chart_docx
from terminator.render.table_section import render_table_section

ROWS = [{"phase": t, "segment": g, "amount": n} for t, g, n in
        (("1", "East", 2), ("1", "West", 8), ("2", "East", 8), ("2", "West", 2))]
RESULT = {"trend": {"items": ROWS}}
BLOCK = {"type": "chart", "metric": "trend", "title": "Grouped trend", "chart_type": "line",
         "rows": "items", "label": "phase", "value": "amount", "unit": "件"}


def section(block):
    return render_table_section(RESULT, {}, SimpleNamespace(id="p", title="Trend"),
                                {"_output_target": "docx", "sections": {"p": {"blocks": [block]}}})


def test_legacy_line_and_migrated_line_render_the_same_two_real_series(tmp_path, monkeypatch):
    seen = []
    draw = chart_docx.line

    def capture(labels, series, *args, **options):
        seen.append((labels, series))
        assert options["grouped"]
        return draw(labels, series, *args, **options)

    monkeypatch.setattr(chart_docx, "line", capture)
    old = next(row for row in section({**BLOCK, "group": "segment"}).splitlines() if row.startswith("[图表]"))
    modern = next(row for row in section({**BLOCK, "chart_options": {"series_field": "segment"}}).splitlines()
                  if row.startswith("[图表]"))
    assert old.split("|")[:7] == modern.split("|")[:7]
    assert set(old.split("|")[7:]) == set(modern.split("|")[7:])
    assert "series_field=segment" in old
    path, _ = chart_docx.chart_for_placeholder(old, {"chapter": RESULT}, tmp_path)
    original = "[图表] trend|items|phase|amount|line|Grouped trend||segment|unit=件"
    archival, _ = chart_docx.chart_for_placeholder(original, {"chapter": RESULT}, tmp_path)
    assert seen == [(["1", "2"], {"East": [2, 8], "West": [8, 2]})] * 2
    with Image.open(Path(path)) as one, Image.open(Path(archival)) as two:
        assert one.size == two.size and one.tobytes() == two.tobytes()


def test_conflicting_or_missing_series_are_not_drawn_as_a_total(tmp_path):
    conflict = section({**BLOCK, "group": "segment", "chart_options": {"series_field": "wrong"}})
    assert "旧分组字段「segment」与当前系列字段「wrong」冲突" in conflict and "[图表]" not in conflict
    unavailable = section({**BLOCK, "group": "wrong"})
    assert "当前没有可用分组" in unavailable and "[图表]" not in unavailable
    archival = "[图表] trend|items|phase|amount|line|Grouped trend||segment|series_field=wrong"
    assert not chart_docx.chart_for_placeholder(archival, {"chapter": RESULT}, tmp_path)[0]
    archival = "[图表] trend|missing|phase|amount|line|Grouped trend||segment"
    assert not chart_docx.chart_for_placeholder(archival, {"chapter": RESULT}, tmp_path)[0]
