from types import SimpleNamespace

from terminator.render.finding_references import (
    chapter_reference_titles,
    finding_preview,
    numbered_references,
    resolve_finding_text,
)
from terminator.render.table_section import TableNumbering, render_table_section


def test_preview_resolves_using_each_items_own_result():
    metrics = {
        "trend": {"peak": {"month": "2026-03", "count": 14361}, "latest": {"count": 14001}},
        "rank": {"items": [{"count": 0, "share_pct": 12.4}]},
    }
    block = {"metric": "trend", "items": [
        {"text": "峰值 {peak.month} / {peak.count}，最新 {latest.count:wan}"},
        {"metric": "rank", "text": "首行 {items.0.count} / {{items.0.share_pct:pct}}"},
        {"metric": "rank", "text": "无第 2 行 {items.1.count}"},
    ]}
    rows = finding_preview(block, metrics.get, fetched=True, preview_titles={}, numbering_enabled=True)
    assert rows[0]["text"] == "峰值 2026年3月 / 14,361，最新 1.4万"
    assert rows[1] == {"metric": "rank", "source": block["items"][1]["text"], "text": "首行 0 / 12.40%", "issues": []}
    assert rows[2]["text"] == "无第 2 行 〔字段待核对〕"
    assert rows[2]["issues"][0]["ref"] == "items.1.count"
    assert "路径" in rows[2]["issues"][0]["reason"]


def test_missing_binding_not_guessed_from_an_unrelated_result():
    assert "未绑定指标" in resolve_finding_text("{total}", {})["issues"][0]["reason"]
    assert resolve_finding_text("{total}", {}, metric="volume", fetched=False) == {"text": "〔待取数〕", "issues": []}
    assert "没有结果" in resolve_finding_text("{total}", {}, metric="volume")["issues"][0]["reason"]
    assert "数字格式" in resolve_finding_text("{total:fake}", {"total": 1}, metric="volume")["issues"][0]["reason"]
    assert "单值" in resolve_finding_text("{total}", {"total": {"value": 1}}, metric="volume")["issues"][0]["reason"]


def test_numbered_targets_are_distinct_from_invalid_references():
    blocks = [{"type": "table", "title": "一览 ABC"},
              {"type": "table", "title": "未发布", "ledger_only": True},
              {"type": "row", "blocks": [{"type": "chart", "title": "成对图"},
                {"type": "chart", "title": "成对图"}]}]
    titles = chapter_reference_titles([{"blocks": blocks}])
    text = "见表 {table_no: 一览 ABC}，复制自 {table_ref:未发布}，以及 {{figure_ref:成对图}}"
    refs = numbered_references(text, preview_titles=titles, numbering_enabled=True)
    assert "〔正式生成时编号：一览 ABC〕" in refs["text"]
    assert ("未发布", "成对图") == tuple(row["ref"] for row in refs["issues"])
    assert "同名" in refs["issues"][1]["reason"]
    assert "未开启" in numbered_references("{table_ref:一览 ABC}", preview_titles=titles)["issues"][0]["reason"]
    # Do not interpret a metric-provided string as a second template.
    out = resolve_finding_text("{title}", {"title": "{table_no:一览 ABC}"}, metric="m",
                               preview_titles=titles, numbering_enabled=True)
    assert out == {"text": "{table_no:一览 ABC}", "issues": []}


def test_static_body_uses_two_pass_table_numbers_including_ascii_titles():
    section = SimpleNamespace(id="one", title="报告")
    num = TableNumbering({"enabled": True})
    num.begin_chapter(2)
    blocks = [{"type": "text", "text": "正文参见 {table_ref:ABC}"},
              {"type": "template", "text": "模板参见 {{table_ref:ABC}}"},
              {"type": "table", "title": "ABC", "metric": "rows", "rows": "items",
               "columns": [{"key": "count", "label": "计数"}]}]
    cfg = {"sections": {"one": {"blocks": blocks}}, "_numbering": num}
    result = {"metric_results": {"rows": {"items": [{"count": 2}]}}}
    num.collect_only = True
    render_table_section(result, {}, section, cfg)
    num.collect_only = False
    num.rewind()
    text = render_table_section(result, {}, section, cfg)
    assert "正文参见 表 2-1" in text
    assert "模板参见 表 2-1" in text
    assert "table_ref" not in text


def test_legacy_and_item_findings_match_preview_except_formal_numbering():
    section = SimpleNamespace(id="s1", title="报告")
    num = TableNumbering({"enabled": True})
    num.begin_chapter(2)
    findings = {"metric": "trend", "items": [{"text": "峰值 {peak.month} / {peak.count}，见 {table_ref:ABC}"},
                  {"metric": "rank", "text": "首行 {items.0.count} / {items.0.share_pct:pct}"},
                  {"metric": "rank", "text": "无字段 {items.1.count}"}]}
    legacy = {"items": [{"metric": "rank", "text": "旧版 {items.0.share_pct:float}"}]}
    body = {"blocks": [{"type": "findings", **findings},
                       {"type": "table", "title": "ABC", "metric": "rank", "rows": "items",
                        "columns": [{"key": "count", "label": "数量"}]}],
            "findings": legacy}
    metrics = {"trend": {"peak": {"month": "2026-03", "count": 3}},
               "rank": {"items": [{"count": 0, "share_pct": 12.5}]}}
    config = {"sections": {"s1": body}, "_numbering": num}
    preview = finding_preview(findings, metrics.get, fetched=True,
                              preview_titles=chapter_reference_titles([body]), numbering_enabled=True)
    report = {"metric_results": metrics}
    num.collect_only = True
    render_table_section(report, {}, section, config)
    num.collect_only = False
    num.rewind()
    text = render_table_section(report, {}, section, config)
    assert preview[0]["text"].replace("〔正式生成时编号：ABC〕", "表 2-1") in text
    assert all(row["text"] in text for row in preview[1:])
    assert "旧版 12.50" in text
    assert "{items." not in text
