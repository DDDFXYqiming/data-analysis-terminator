from io import BytesIO

from openpyxl import Workbook
import pytest

from terminator.analysis.metrics._registry import metric_module
from terminator.analysis.metrics.execution import _request
from terminator.analysis.metrics.standalone.history_list import parse_source
from terminator.api.history_list import inspect_history_list
from terminator.config.schema import MetricDefinition


def test_selected_workbook_sheet_states_and_file_is_not_a_data_source():
    book = Workbook()
    book.active.title = "说明"
    book.active.append(["名称", "名称"])
    empty = book.create_sheet("空清单")
    empty.append(["短语", "省份"])
    actual = book.create_sheet("映射")
    actual.append(["短语", "省份", "状态"])
    actual.append(["换水", "北省", "待复核"])
    distant = book.create_sheet("过长")
    distant.append(["短语", "省份"])
    distant["B202"] = "必须报错而不是漏行"
    formula = book.create_sheet("公式")
    formula.append(["短语", "省份"])
    formula.append(["=1+1", "北省"])
    saved = BytesIO()
    book.save(saved)
    raw = saved.getvalue()

    initial = inspect_history_list(raw, "issues.xlsx")
    assert initial.sheet == "说明" and "表头" in initial.issue and "映射" in initial.sheets
    assert inspect_history_list(raw, "issues.xlsx", selected="空清单").rows == []
    assert inspect_history_list(raw, "issues.xlsx", selected="映射").rows == [["换水", "北省", "待复核"]]
    assert "200 行" in inspect_history_list(raw, "issues.xlsx", selected="过长").issue
    assert "公式转成值" in inspect_history_list(raw, "issues.xlsx", selected="公式").issue
    assert inspect_history_list("短语,省份\r\n".encode(), "issues.csv").rows == []
    with pytest.raises(ValueError, match="列和表头不一致"):
        inspect_history_list("短语,省份\r\n换水".encode(), "issues.csv")
    with pytest.raises(ValueError, match="没有|请选择"):
        inspect_history_list(b"", "issues.xlsx")


def definition(source, **params):
    return MetricDefinition(id="issues", module="history_compare", params={
        "province_field": "region", "content_field": "body", "theme_field": "topic",
        "history_items": source, **params,
    })


def test_missing_empty_zero_and_union_are_not_interchangeable():
    module = metric_module("history_compare")
    missing = module.normalize(definition(None), {}, {})
    empty = module.normalize(definition({"rows": []}), {}, {})
    assert missing["source_state"] == "unconnected" and missing["total_items"] is None
    assert empty["source_state"] == "empty" and empty["total_items"] == 0
    for value in (missing, empty):
        assert value["total_matches"] is None and value["top_rows"] == [] and value["resolved_active"] is None

    source = {"rows": [{"phrase": "换水", "province": "北省、南省", "theme": "供水", "resolved": "否"}]}
    report_scope = {"term": {"month": "202603"}}
    chosen = definition(source, scope="all")
    req = _request(chosen, {"query": report_scope})
    assert req.body["query"]["bool"]["filter"][0] == report_scope
    assert req.body["aggs"]["history_scope"]["filters"]["filters"]["h0_theme"]["bool"]["filter"] == [
        {"terms": {"region": ["北省", "南省"]}}, {"term": {"topic": "供水"}}]

    def response(count, text, theme):
        return {"hits": {"total": {"value": count, "relation": "eq"}},
                "aggregations": {"history_scope": {"buckets": {
                    "h0": {"doc_count": count}, "h0_text": {"doc_count": text}, "h0_theme": {"doc_count": theme},
                }}}}
    zero = module.normalize(chosen, response(0, 0, 0), {})
    assert zero["source_state"] == "connected" and zero["total_matches"] == 0 and zero["absent_items"] == 1
    assert "不代表已解决" in zero["all_rows"][0]["current_status"]
    actual = module.normalize(chosen, response(3, 2, 2), {})
    row = actual["all_rows"][0]
    assert row["count"] == 3 and row["phrase_count"] == row["theme_count"] == 2 and row["object_count"] is None
    assert row["history_resolved"] == "否" and actual["matched_volume"] == 3
    with pytest.raises(ValueError, match="完整"):
        module.normalize(chosen, {}, {})


def test_invalid_choice_is_not_mistaken_for_empty_and_hidden_columns_not_accepted():
    with pytest.raises(ValueError, match="短语"):
        parse_source({"rows": [{"phrase": " ", "province": "北省"}]})
    with pytest.raises(ValueError, match="无效"):
        parse_source({"rows": [{"phrase": "换水", "province": "北省", "other": "ignored"}]})
    with pytest.raises(ValueError, match="公式形态"):
        parse_source({"rows": [{"phrase": "换水", "province": "北省", "problem": " =待核对"}]})
    assert parse_source("null") is None
    assert parse_source('{"rows":[]}') == {"rows": []}


def test_preexisting_history_only_resolves_inside_profile_and_inline_overrides_without_reading(tmp_path):
    profile = tmp_path / "plan"
    profile.mkdir()
    book = Workbook()
    book.active.append(["匹配短语", "区域"])
    book.save(profile / "worklist.xlsx")
    module = metric_module("history_compare")
    older = MetricDefinition(id="older", module="history_compare", params={"source_path": "worklist.xlsx"})
    assert module.normalize(older, {}, {"profile_path": str(profile)})["source_state"] == "empty"
    assert module.normalize(older, {}, {"profile_path": str(tmp_path / "another")})["source_state"] == "unconnected"
    modern = definition(None, source_path="worklist.xlsx")
    assert module.normalize(modern, {}, {"profile_path": str(profile)})["source_state"] == "unconnected"


@pytest.mark.parametrize("value, expected", [(None, "unconnected"), ({"rows": []}, "empty")])
def test_form_trial_returns_a_known_source_state_without_a_search(tmp_path, value, expected):
    from terminator.api import modules

    target = tmp_path / "test_plan"
    target.mkdir()
    metric = {"id": "history", "module": "history_compare", "history_items": value}
    plan = modules.preview_plan(target.name, metric, profiles_dir=tmp_path, profile_config={
        "data": {"adapter": "excel", "es_index": "not_queried", "field_types": {}},
        "metrics": {"metrics": [metric]},
    })
    assert modules.run_metric_preview(target.name, metric, plan=plan)["source_state"] == expected
