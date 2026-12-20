import pytest

from terminator.analysis.metrics.standalone import duplicate_groups
from terminator.analysis.metrics.standalone.duplicate_exact import ExactPolicy, calendar_month
from terminator.api.modules import module_schema, preview_plan
from terminator.config.schema import MetricDefinition


def hit(text, order, created, province="北", grid="同名网格", month=None, theme=""):
    return {"_source": {"content": text, "record_id": order, "created_at": created, "region": province,
                        "entity_id": grid, "month_code": month, "topic": theme}}


def normalize(rows, **params):
    metric = MetricDefinition(id="duplicate", module="duplicate_groups",
                              params={"duplicate_key":"province_grid_raw", **params})
    return duplicate_groups.Module().normalize_pages(metric, [rows[:2], rows[2:]], {})


def data():
    return [
        hit("短文", "A1", "2026-02-16T08:00:00+08:00"),
        hit("短文", "A1", "2026-02-16T00:00:00Z"),
        hit("短文", "A2", "2026-03-01T00:00:01"),
        hit("短文", "A3", "2026-03-01T00:00:02"),
        hit("短文", "S1", "2026-03-01T00:00:02", province="南"),
        hit("短 文", "W1", "2026-03-01T00:00:02"),
        hit("短\t文", "W2", "2026-03-01T00:00:02"),
        hit("短文", "G1", "2026-03-01", grid=" "),
        hit("短文", "P1", "2026-03-01", province=""),
        hit(" \t ", "E1", "2026-03-01"),
    ]


def test_exact_province_and_source_text_do_not_merge_spaces_cross_province_or_time_aliases(monkeypatch):
    monkeypatch.setattr(duplicate_groups, "hash", lambda key: 42, raising=False)
    total = normalize(data())
    assert total["exact_totals"] == {
        "all_rows": 10, "eligible_rows": 7, "excluded_rows": 3, "groups": 1, "involved_rows": 4,
        "leave_one_excess": 3, "distinct_orders": 3, "distinct_created_times": 3,
    }
    assert total["exact_exclusion_rows"] == [
        {"reason":"blank_content", "count":1}, {"reason":"blank_grid", "count":1}, {"reason":"blank_province", "count":1},
    ]
    assert [(row["province"],row["group_count"],row["count"],row["reducible"]) for row in total["province_summary_rows"]] == [
        ("北",1,4,3),
    ]
    assert total["exact_rows"][0]["order_count"] == 3
    assert total["exact_rows"][0]["time_count"] == 3

    monthly = normalize(data(), duplicate_window="per_month")
    assert monthly["exact_totals"] == {**total["exact_totals"], "groups": 2, "leave_one_excess": 2}
    assert {(r["month"],r["count"],r["time_count"]) for r in monthly["exact_rows"]} == {
        ("2026-02",2,1), ("2026-03",2,2),
    }
    assert monthly["province_summary_rows"][0]["reducible"] == 2
    threshold = normalize(data(), duplicate_window="per_month", duplicate_min_repeats=3)
    assert threshold["exact_totals"]["groups"] == 0 and threshold["min_repeat"] == 3


def test_policy_can_reproduce_legacy_or_allow_missing_keys_without_hiding_exclusions():
    legacy = normalize(data(), duplicate_key="legacy_grid_normalized", min_chars=1)
    assert legacy["exact_rows"][0]["count"] == 8 and legacy["exact_rows"][0]["sample"] == "短文"
    assert legacy["exact_rules"]["province_additive"] is False
    rows = [hit("字","id1","不是日期",province="",month="202603"),
            hit("字","","不是日期",province="  ",month="2026-03"),
            hit("字","lost","不是日期",province="",month="2026-99")]
    modern = normalize(rows, duplicate_window="per_month", duplicate_month_field="month_code", duplicate_blank_keys="group")
    assert modern["exact_totals"] == {"all_rows":3,"eligible_rows":2,"excluded_rows":1,"groups":1,"involved_rows":2,
                                     "leave_one_excess":1,"distinct_orders":1,"distinct_created_times":0}
    assert modern["exact_exclusion_rows"] == [{"reason":"unknown_month","count":1}]
    assert [(r["province"],r["count"],r["reducible"]) for r in modern["province_summary_rows"]] == [("",2,1)]
    assert calendar_month("2026-02-30") == ""
    assert calendar_month("202603") == "2026-03"


def test_similarity_candidates_never_increase_exact_totals_and_config_survives_preview(tmp_path):
    rows = [hit("设备定期检查","one","2026-03-02",theme="维护"),
            hit("设备定期检验","two","2026-03-02",theme="维护"),
            hit("设备定期检查","three","2026-03-02",province="南",theme="维护")]
    out = normalize(rows, similarity_threshold=0.7)
    assert out["exact_totals"]["groups"] == 0 and out["exact_totals"]["leave_one_excess"] == 0
    assert out["similar_group_count"] == 1 and out["similar_rows"][0]["count"] == 2
    original = {"id":"dup","module":"duplicate_groups","reason_prompt":"正式才运行","duplicate_month_field":"month_code"}
    profile = {"metrics":{"metrics":[original]},"data":{}}
    direct = preview_plan("sample",original, profiles_dir=tmp_path,profile_config=profile)
    assert not direct.llm_ids and original["reason_prompt"] == "正式才运行"
    summary = {"id":"summary","module":"chapter_summary","inputs":{"重复":"dup"}}
    dependent = preview_plan("sample", summary, profiles_dir=tmp_path,profile_config=profile)
    assert dependent.llm_ids == {"summary","dup"}
    schema = module_schema("duplicate_groups")
    assert "exact_rows" in schema["result_schema"]["rowSets"]
    assert ExactPolicy.parse(original).min_chars == 4


@pytest.mark.parametrize("params", [
    {"duplicate_key":"unknown"}, {"duplicate_window":"no"}, {"duplicate_blank_keys":"no"},
    {"duplicate_min_repeats":1}, {"duplicate_min_repeats":True}, {"duplicate_month_field":" "},
])
def test_bad_new_rule_does_not_silently_fall_back_to_legacy(params):
    with pytest.raises(ValueError):
        ExactPolicy.parse(params)


def test_storage_uses_real_content_equality_including_embedded_nul():
    rows = [hit("相同\0甲","first","2026-03-01"), hit("相同\0乙","second","2026-03-01"),
            hit("相同\0甲","third","2026-03-01")]
    got = normalize(rows)
    assert got["exact_totals"]["groups"] == 1 and got["exact_totals"]["involved_rows"] == 2
    assert got["exact_rows"][0]["sample"] == "相同\0甲"


def test_invalid_saved_rules_leave_old_file_intact(tmp_path, monkeypatch):
    import importlib
    import json

    from fastapi.testclient import TestClient

    api = importlib.import_module("terminator.api.app")
    monkeypatch.setattr(api,"PROFILES_DIR",tmp_path)
    target = tmp_path / "sample"
    target.mkdir()
    old = {"id":"duplicate","module":"duplicate_groups","similarity_threshold":"0.9","min_chars":0,
           "unsupported_old":{"untouched":True}}
    (target/"data.json").write_text("{}")
    (target/"report.json").write_text("{}")
    metrics = target/"metrics.json"
    metrics.write_text(json.dumps({"metrics":[old]}))
    original = metrics.read_bytes()
    req = {"id":"duplicate","module":"duplicate_groups","expected_metric":json.dumps(old)}
    client = TestClient(api.app)
    url = "/api/profiles/sample/metrics"
    for params in ({"duplicate_window":"something"}, {"duplicate_min_repeats":1}, {"similarity_threshold":1.1}):
        bad = client.post(url,json={**req,"params":params})
        assert bad.status_code==400,bad.text
        assert metrics.read_bytes()==original
    saved = client.post(url,json={**req,"params":{"duplicate_min_repeats":3}})
    assert saved.status_code==201,saved.text
    assert json.loads(metrics.read_text())["metrics"]==[{**old,"duplicate_min_repeats":3}]


def province_fixture():
    """Rows also used by the synthetic Linux ES/Chrome acceptance."""
    groups = [
        ("甲区", "有效首位", "合成内部文串甲一", "登记对象", (1, 5)),
        ("甲区", "有效次位", "合成内部文串甲二", "登记对象", (2, 2)),
        ("甲区", "兜底", "合成内部文串甲兜", "登记对象", (4, 4)),
        ("乙区", "有效乙", "合成内部文串乙一", "登记对象", (0, 12)),
        ("丙区", "有标签但属于兜底对象", "合成内部文串丙一", "兜底对象", (1, 2)),
        ("丁区", "没有重复", "合成内部单例丁一", "登记对象", (1, 0)),
        ("丁区", "没有重复", "合成内部单例丁二", "登记对象", (0, 1)),
        ("甲区", "没有重复", "合成内部单例甲一", "登记对象", (0, 1)),
        ("甲区", "没有重复", "", "登记对象", (0, 1)),
        ("戊区", "不参与", "", "登记对象", (0, 1)),
    ]
    out = []
    for region, theme, text, obj, months in groups:
        for month, count in enumerate(months, 1):
            for _ in range(count):
                i = len(out) + 1
                item = hit(text, f"{i:04d}", f"2026-{month:02d}-01T00:{i:02d}:00", province=region, theme=theme)
                item["_source_row"] = i
                item["_source"]["object"] = obj
                out.append(item)
    return out


@pytest.mark.parametrize("review", [False, True])
def test_province_overview_totals_lead_denominators_and_zero_keep_legacy_meanings(review):
    from types import SimpleNamespace

    params = {"duplicate_key":"province_grid_raw", "fallback_labels":["兜底"],
              "fallback_objects":["兜底对象"], "top_size":1, "duplicate_similar_evidence":review}
    fields = dict.fromkeys(("content","record_id","created_at","region","entity_id","topic","object"), "keyword")
    context = {"skip_llm":True, "data_profile":{"engine":"duckdb", "field_types":fields,
               "theme_meanings":{"有效首位":"已登记主题解释"}},
               "snapshot":SimpleNamespace(schema=fields, version=8)}
    got = duplicate_groups.Module().normalize_pages(
        MetricDefinition(id="duplicate", module="duplicate_groups", params=params),
        [province_fixture()[:9], province_fixture()[9:]], context,
    )
    rows = got["province_overview_rows"]
    assert [(r["province"], r["province_total_rows"], r["province_eligible_rows"], r["province_group_count"],
             r["province_duplicate_rows"], r["province_excess_rows"], r["top_theme_rows"], r["status"]) for r in rows] == [
        ("甲区",20,19,3,18,15,6,"has_theme"), ("乙区",12,12,1,12,11,12,"has_theme"),
        ("丙区",3,3,1,3,2,None,"no_valid_theme"), ("丁区",2,2,0,0,0,None,"no_duplicates"),
        ("戊区",1,0,None,None,None,None,"not_evaluable"),
    ]
    first = rows[0]
    assert (first["top_theme"], first["top_theme_meaning"], first["top_theme_evidence"]) == (
        "有效首位", "已登记主题解释", "6条",
    )
    assert (first["province_share_pct"],first["top_theme_share_pct"],first["top_theme_province_share_pct"]) == (90,33.33,30)
    assert rows[3]["province_share_pct"] == 0 and rows[3]["top_theme"] is None
    assert rows[4]["province_share_pct"] is None and rows[4]["top_theme"] is None
    assert "合成内部文串" not in str(rows) and "0001" not in str(rows)
    assert len(got["exact_rows"]) == 1  # Detail display cap is independent of the province row set.
    assert got["province_repeat_total"] == 21  # Legacy: 6+12+3 (object fallback not excluded there).
    assert [r["province"] for r in got["province_rows"]] == ["乙区","甲区","丙区"]
    assert [r["province"] for r in got["province_summary_rows"]] == ["甲区","乙区","丙区"]
    for source, target in (("province_group_count","groups"),("province_duplicate_rows","involved_rows"),
                           ("province_excess_rows","leave_one_excess"),("province_total_rows","all_rows")):
        assert sum(r[source] or 0 for r in rows) == got["exact_totals"][target]
    if review:
        assert got["similar_review"]["source_version"] == 8
        assert got["province_rows"][0]["example"] == ""


def test_province_overview_window_recalculates_and_old_policy_does_not_invent_new_scope():
    rows = province_fixture()
    combined = normalize(rows, fallback_labels=["兜底"], fallback_objects=["兜底对象"])
    monthly = normalize(rows, duplicate_window="per_month", fallback_labels=["兜底"], fallback_objects=["兜底对象"])
    assert combined["exact_totals"]["involved_rows"] == 33
    assert monthly["exact_totals"]["involved_rows"] == 31
    assert [(r["province"], r["province_duplicate_rows"], r["top_theme_rows"]) for r in monthly["province_overview_rows"]] == [
        ("甲区",17,5),("乙区",12,12),("丙区",2,None),("丁区",0,None),("戊区",None,None),
    ]
    assert normalize(rows, duplicate_key="legacy_grid_normalized")["province_overview_rows"] == []
    assert normalize([])["province_overview_rows"] == []
    col = module_schema("duplicate_groups")["result_schema"]["rowSets"]["province_overview_rows"]
    assert col["province_duplicate_rows"]["nullable"] and col["top_theme_rows"]["nullable"]
