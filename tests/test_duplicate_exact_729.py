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
