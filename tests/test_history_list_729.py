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


EXACT_ROWS = {"rows": [
    {"phrase": "Water", "province": "北、东、北", "year": "2024-12", "resolved": "未解决", "problem": "历史甲"},
    {"phrase": "Water", "province": "北、南", "year": "2025-05", "resolved": "已解决", "problem": "历史乙"},
    {"phrase": "Other", "province": "北", "year": "2025-11", "resolved": "待复核"},
]}


def exact(source=EXACT_ROWS, **params):
    return definition(source, history_match_mode="exact_label", content_field="", **params)


def payload(*, national=5, local=3):
    return {
        "hits": {"total": {"value": national, "relation": "eq"}},
        "aggregations": {"history_exact": {"buckets": {
            k: {"doc_count": n} for k, n in
            {"n0":national, "n1":0, "r0":2 if national else 0, "r1":2 if national else 0,
             "r2":0, "regional_union":local}.items()
        }}},
    }


def test_exact_label_has_only_exact_queries_and_independent_regional_union():
    mod = metric_module("history_compare")
    where = {"term": {"month": "202603"}}
    body = _request(exact(scope="all"), {"query":where}).body
    assert body["query"]["bool"]["filter"] == [where, {"terms":{"topic":["Water","Other"]}}]
    filters = body["aggs"]["history_exact"]["filters"]["filters"]
    assert filters["r0"]["bool"]["filter"] == [
        {"term":{"topic":"Water"}}, {"terms":{"region":["北","东"]}},
    ]
    assert filters["regional_union"]["bool"]["should"][0]["bool"]["filter"][1] == {"terms":{"region":["东","北","南"]}}
    assert "match_phrase" not in str(body) and "wildcard" not in str(body)
    out = mod.normalize(exact(), payload(), {})
    rows = out["exact_label_rows"]
    assert [(r["history_row"], r["year"], r["history_resolved"], r["national_count"], r["regional_count"]) for r in rows] == [
        (1, "2024-12", "未解决", 5, 2), (2, "2025-05", "已解决", 5, 2), (3, "2025-11", "待复核", 0, 0),
    ]
    assert out["exact_label_totals"] == {"history_rows":3,"unique_national_count":5,"unique_regional_count":3}
    # The old result slots do not start returning numbers from a different definition.
    assert out["all_rows"] == [] and out["total_matches"] is None and out["total_items"] is None
    assert "为零" in rows[2]["match_state"] and "已解决" not in rows[2]["match_state"]


def test_exact_label_no_data_and_unknown_never_fake_zeros():
    mod = metric_module("history_compare")
    for source, state, expected in ((None, "unconnected", None), ({"rows":[]}, "empty", 0)):
        metric = exact(source)
        assert mod.build_query(metric, {}) is None
        result = mod.normalize(metric, {}, {})
        assert result["source_state"] == state
        assert result["exact_label_totals"] == {
            "history_rows":expected, "unique_national_count":None, "unique_regional_count":None,
        }
    zero = mod.normalize(exact(), payload(national=0, local=0), {})
    assert zero["source_state"] == "connected" and zero["available"] and zero["exact_label_rows"][0]["regional_count"] == 0
    partial = payload()
    partial["hits"]["total"]["relation"] = "gte"
    with pytest.raises(ValueError, match="未知"):
        mod.normalize(exact(), partial, {})
    incomplete = payload()
    incomplete["aggregations"]["history_exact"]["buckets"].pop("r2")
    with pytest.raises(ValueError, match="未知"):
        mod.normalize(exact(), incomplete, {})


def test_exact_label_checks_only_selected_mapping_and_rejects_normalized_or_nonkeyword():
    mod = metric_module("history_compare")
    from types import SimpleNamespace
    from unittest.mock import Mock

    def field(name, **kwargs):
        return {"full_name":name,"mapping":{name.split(".")[-1]:{"type":"keyword",**kwargs}}}

    selected = {"authorized-index": {"mappings":{"region":field("region"),"topic":field("topic")}}}
    lookup = Mock(return_value=selected)
    context = {"es":SimpleNamespace(indices=SimpleNamespace(get_field_mapping=lookup)), "es_index":"authorized-alias"}
    mod.build_query(exact(), context)
    lookup.assert_called_once_with(index="authorized-alias", fields=["region","topic"])
    variant = selected["authorized-index"]["mappings"]
    for kwargs in ({"normalizer":"lowercase"}, {"type":"text"}, {"ignore_above":2}, {"index":False}, {"null_value":"Water"}):
        variant["topic"] = field("topic", **kwargs)
        with pytest.raises(ValueError, match="完整值"):
            mod.build_query(exact(), context)
    with pytest.raises(ValueError, match="明确索引"):
        mod.build_query(exact(), {**context,"es_index":"*"})
    variant["topic.keyword"] = field("topic.keyword")
    variant["topic"] = field("topic", type="text")
    assert mod.build_query(exact(theme_field="topic.keyword"), context)
    variant["topic"] = field("topic",type="nested")
    with pytest.raises(ValueError, match="完整值"):
        mod.build_query(exact(theme_field="topic.keyword"), context)


def test_exact_historical_rowset_contract_is_opt_in():
    from terminator.analysis.metrics.result_contract import describe

    assert "exact_label_rows" not in describe("history_compare")["rowSets"]
    contract = describe("history_compare", {"history_match_mode":"exact_label"})
    assert contract["rowSets"]["exact_label_rows"]["regional_count"]["type"] == "integer"
    assert contract["scalars"]["exact_label_totals.unique_regional_count"]["nullable"]


def synthetic_history_facts():
    inputs = (
        ("202602", "Water", ["北","东"]), ("202602", "Water", "东"),
        ("202602", "Water", "南"), ("202602", "Water", "西"),
        ("202602", "water", "北"), ("202602", "Water Repair", "北"), ("202602", "Unrelated", "北"),
        ("202603", "Water", "东"), ("202603", "Water", "东"), ("202603", "Water", "西"),
        ("202603", "Water", "西"), ("202603", "Other", "北"), ("202603", "water", "北"),
    )
    return [
        {"ticket":f"{i:04d}", "region":region, "topic":topic, "body":"示例正文含 Water 和 Other",
         "data_month":month, "day":f"{month[:4]}-{month[-2:]}-{i:02d}"}
        for i, (month, topic, region) in enumerate(inputs, 1)
    ]


def test_real_es_exact_history_facts_in_two_months():
    import os
    from uuid import uuid4

    from elasticsearch import Elasticsearch, helpers

    url = os.environ.get("DAT_TEST_ES_URL")
    if not url:
        pytest.skip("需要本地可丢弃的 Elasticsearch")
    mod = metric_module("history_compare")
    index = "synthetic-history-exact-" + uuid4().hex
    with Elasticsearch(url) as es:
        fields = {name:{"type":"keyword"} for name in ("ticket", "data_month", "region", "topic")}
        fields.update(body={"type":"text"}, day={"type":"date"}, bad={"type":"keyword","normalizer":"lowercase"})
        es.indices.create(index=index, settings={"number_of_replicas":0}, mappings={"properties":fields})
        try:
            helpers.bulk(es, [{"_index":index, "_id":row["ticket"], "_source":row}
                              for row in synthetic_history_facts()], refresh=True)
            outcomes = {
                "202602":([4,4,0],[2,2,0],4,3),
                "202603":([4,4,1],[2,0,1],5,3),
            }
            for month, (nation_by_row, local_by_row, unique_nation, unique_local) in outcomes.items():
                context = {"es":es,"es_index":index,"query":{"term":{"data_month":month}}}
                metric = exact()
                plan = _request(metric, context)
                assert plan.standalone
                got = mod.normalize(metric, es.search(index=index, body=plan.body), context)
                assert [r["national_count"] for r in got["exact_label_rows"]] == nation_by_row
                assert [r["regional_count"] for r in got["exact_label_rows"]] == local_by_row
                assert got["exact_label_totals"]["unique_national_count"] == unique_nation
                assert got["exact_label_totals"]["unique_regional_count"] == unique_local
                with pytest.raises(ValueError, match="无归一化"):
                    mod.build_query(exact(theme_field="bad"), context)
        finally:
            es.indices.delete(index=index)
