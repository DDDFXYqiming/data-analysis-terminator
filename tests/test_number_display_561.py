import json
from datetime import date
from pathlib import Path

import pytest

from terminator.render.number_display import alert_color, display_link, display_text, excel_format, select_rule, validate_rule

CASES = json.loads((Path(__file__).parent / "fixtures/number_display_561.json").read_text())


@pytest.mark.parametrize("case", CASES)
def test_identical_browser_and_document_display(case):
    rule = validate_rule(case["rule"])
    assert display_text(case["value"], rule, case.get("legacy")) == case["text"]
    assert excel_format(case["value"], rule, case.get("legacy")) == case["excel"]


def test_column_metric_global_legacy_and_safe_values():
    display = {"global": {"digits": 2}, "metrics": {"a": {"digits": 3}}}
    assert select_rule(display, "a", {"number_display": {"digits": 0}}) == ({"digits": 0}, "column")
    assert select_rule(display, "a", {}) == ({"digits": 3}, "metric")
    assert select_rule(display, "a", {"number_display": {"source": "global"}}) == ({"digits": 2}, "global")
    assert select_rule(display, "b", {"format": "int"}) == ({"digits": 2}, "global")
    assert select_rule({}, "a", {"format": "int"}) == (None, "legacy")
    assert alert_color(0, {"alert_below": 2}) and not alert_color(None, {"alert_below": 2})
    assert excel_format(date(2026, 9, 1), {"kind": "date", "date_style": "month_cn"}) == 'yyyy"年"m"月"'
    rule = {"kind": "link"}
    assert display_link("https://example.org/a", rule) == "https://example.org/a"
    assert display_link("file:///tmp/x", rule) is None
    assert display_link("https://fake@example.org/a", rule) is None
    assert display_link("javascript:alert(1)", rule) is None
    for bad in ({"digits": 7}, {"pattern": "0;@;<content>"}, {"kind": "some"}, {"suffix": 'a"b'}):
        with pytest.raises(ValueError):
            validate_rule(bad)


def test_display_alert_and_link_metadata_is_typed_and_safe():
    from terminator.render.blocks import Table, markdown_to_blocks
    from terminator.render.md_to_html import _md_to_html
    from terminator.render.table_section import _table

    block = {"metric": "volume", "rows": "items", "columns": [
        {"key": "value", "number_display": {"digits": 1, "alert_above": 5}},
        {"key": "site", "number_display": {"kind": "link", "max_chars": 10}},
    ]}
    data = {"items": [{"value": 12, "site": "https://example.org?q=a&b=true"},
                      {"value": None, "site": "javascript:alert(1)"}]}
    html = _md_to_html("\n".join(_table(data, block, target="html")))
    assert 'style="color:#a61d24"' in html and 'href="https://example.org?q=a&amp;b=true"' in html
    assert 'href="javascript:' not in html
    parsed = next(item for item in markdown_to_blocks("\n".join(_table(data, block, target="docx"))) if isinstance(item, Table))
    assert parsed.display_alerts == ((True, False), (False, False))
    assert parsed.display_links == ((None, "https://example.org?q=a&b=true"), (None, None))
    markdown = "\n".join(_table(data, block))
    assert "(https://example.org?q=a&b=true)" in markdown and "（超出显示阈值）" in markdown


def test_ledger_display_does_not_invalidate_result_revision(tmp_path, monkeypatch):
    from terminator.analysis import result_store
    from terminator.config.profile import metric_requirements_from_profile
    from terminator.config.settings import Settings

    monkeypatch.setattr(result_store, "revision", lambda *args: ["test", {"0": 1}, 2])
    cfg = {"report": {}, "data": {}, "metrics": {"metrics": [
        {"id": mid, "module": "count_total"} for mid in ("a", "b")
    ]}}

    def identity(ledgers):
        cfg["render"] = {"ledgers": ledgers}
        required = metric_requirements_from_profile(cfg)
        return result_store.ResultStore(tmp_path, cfg, required, Settings()).key()

    original = {"one": {"metric": "a", "sheets": [{"sheet_name": "同版", "rows": "items", "columns": [{"key": "count"}]}]}}
    updated = {"one": {"metric": "a", "sheets": [{"sheet_name": "同版", "rows": "items", "columns": [{"key": "count", "number_display": {"digits": 2}}]}]}}
    before = identity(original)
    assert before and before.canvas and identity(updated) == before
    assert identity({"one": {**updated["one"], "metric": "b"}}) != before
    assert identity({"one": {"metric": "a", "sheets": [{"sheet_name": "同版", "rows": "different", "columns": [{"key": "count"}]}]}}) == before
