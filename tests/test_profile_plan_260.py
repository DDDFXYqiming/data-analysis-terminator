from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from terminator.api.app import create_app


@pytest.fixture()
def client(tmp_path, monkeypatch):
    profiles = tmp_path / "profiles"
    profiles.mkdir()
    import sys

    import terminator.api.app  # noqa: F401 — 确保模块已加载

    # 不能用 `import terminator.api.app as m` —— `terminator/api/__init__.py`
    # 里 `from terminator.api.app import app` 把模块属性 `app` 覆盖成了
    # FastAPI 实例，所以那样 import 拿到的是 app 对象，不是模块。
    app_mod = sys.modules["terminator.api.app"]

    monkeypatch.setattr(app_mod, "PROFILES_DIR", profiles)
    return TestClient(create_app()), profiles


def _payload(name: str, **over):
    base = {
        "name": name,
        "title": "测试标题",
        "fields": [
            {"name": "branch_name", "type": "string", "role": "display"},
            {"name": "month_key", "type": "string", "role": "display"},
        ],
        "metrics": [
            {"id": "m_month", "module": "terms_distribution", "field": "month_key"},
            {"id": "m_branch", "module": "terms_distribution", "field": "branch_name"},
        ],
        "chapters": [
            {
                "id": "c1", "number": 1, "title": "月度与分馆",
                "sections": [
                    {"id": "s_m", "title": "月度走势", "renderer": "table_section", "metrics": ["m_month"]},
                    {"id": "s_b", "title": "分馆排名", "renderer": "table_section", "metrics": ["m_branch"]},
                ],
            }
        ],
        "sections": {
            "s_m": {"blocks": [{"type": "table", "metric": "m_month", "rows": "items"}]},
            "s_b": {"blocks": [{"type": "table", "metric": "m_branch", "rows": "items"}]},
        },
    }
    base.update(over)
    return base


def test_plan_creates_requested_structure(client):
    test_client, profiles = client
    resp = test_client.post("/api/profiles", json=_payload("plan_ok"))
    assert resp.status_code == 200, resp.text

    report = json.loads((profiles / "plan_ok" / "report.json").read_text(encoding="utf-8"))
    chapters = report["chapters"]
    assert len(chapters) == 1
    assert [s["id"] for s in chapters[0]["sections"]] == ["s_m", "s_b"]
    # 不是自动推导的那一个 —— 用户要的才在
    assert [s["metrics"] for s in chapters[0]["sections"]] == [["m_month"], ["m_branch"]]

    metrics = json.loads((profiles / "plan_ok" / "metrics.json").read_text(encoding="utf-8"))
    assert [m["id"] for m in metrics["metrics"]] == ["m_month", "m_branch"]


def test_plan_sections_land_in_render(client):
    """render.yaml 的 sections 键必须和小节 id 一致，否则块挂不上。"""
    test_client, profiles = client
    assert test_client.post("/api/profiles", json=_payload("plan_render")).status_code == 200
    text = (profiles / "plan_render" / "render.yaml").read_text(encoding="utf-8")
    assert "s_m" in text and "s_b" in text


def test_unknown_module_rejected_and_nothing_written(client):
    test_client, profiles = client
    bad = _payload("plan_badmod", metrics=[{"id": "x", "module": "no_such_module_xyz"}])
    bad["chapters"][0]["sections"] = [
        {"id": "s1", "title": "s", "renderer": "table_section", "metrics": ["x"]}
    ]
    bad["sections"] = {"s1": {"blocks": []}}
    resp = test_client.post("/api/profiles", json=bad)
    assert resp.status_code == 400
    assert "没有这个模块" in resp.text
    # 关键：没有留下半成品
    assert not (profiles / "plan_badmod").exists()


def test_metric_reference_must_exist(client):
    test_client, profiles = client
    bad = _payload("plan_badref")
    bad["chapters"][0]["sections"][0]["metrics"] = ["ghost_metric"]
    resp = test_client.post("/api/profiles", json=bad)
    assert resp.status_code == 400
    assert "ghost_metric" in resp.text
    assert not (profiles / "plan_badref").exists()


def test_renderer_required(client):
    """renderer 拼错会渲染成「此章节使用占位渲染器」—— 产物看着有内容其实是假的。"""
    test_client, profiles = client
    bad = _payload("plan_badrender")
    del bad["chapters"][0]["sections"][0]["renderer"]
    resp = test_client.post("/api/profiles", json=bad)
    assert resp.status_code == 400
    assert "renderer" in resp.text
    assert not (profiles / "plan_badrender").exists()


def test_duplicate_name_does_not_overwrite(client):
    test_client, profiles = client
    assert test_client.post("/api/profiles", json=_payload("plan_dup")).status_code == 200
    before = (profiles / "plan_dup" / "report.json").read_text(encoding="utf-8")

    resp = test_client.post("/api/profiles", json=_payload("plan_dup", title="另一个标题"))
    assert resp.status_code == 409
    after = (profiles / "plan_dup" / "report.json").read_text(encoding="utf-8")
    assert after == before, "同名创建把原档案改了"


def test_plan_without_metrics_rejected(client):
    """给了章节就必须给指标 —— 章节里引用的指标得有定义。"""
    test_client, profiles = client
    bad = _payload("plan_nometrics")
    bad["metrics"] = []
    resp = test_client.post("/api/profiles", json=bad)
    assert resp.status_code == 400
    assert "metrics" in resp.text
    assert not (profiles / "plan_nometrics").exists()


def test_without_plan_keeps_auto_inference(client):
    """不给计划时行为一个字不变 —— 只测新路径等于没测。"""
    test_client, profiles = client
    plain = {
        "name": "plan_auto",
        "title": "自动",
        "fields": [{"name": "branch_name", "type": "string", "role": "display"}],
    }
    assert test_client.post("/api/profiles", json=plain).status_code == 200
    report = json.loads((profiles / "plan_auto" / "report.json").read_text(encoding="utf-8"))
    assert report["chapters"], "没给计划时仍然要自动推导出至少一章"


@pytest.mark.parametrize(
    "patch,location",
    [
        ({"inputs": ["m_month"]}, "inputs"),
        ({"inputs": False}, "inputs"),
        ({"inputs": None}, "inputs"),
        ({"inputs": {"": "m_month"}}, "inputs"),
        ({"inputs": {"base": " m_month "}}, "inputs.base"),
        ({"inputs": {"base": ["m_month"]}}, "inputs.base"),
        ({"module": " terms_distribution "}, "module"),
        ({"field": " branch_name "}, "field"),
        ({"field": ["branch_name"]}, "field"),
        ({"field": None}, "field"),
        ({"id": ["m_branch"]}, "metrics[1]"),
    ],
)
def test_invalid_metric_rejected_before_creation(client, patch, location):
    api, root = client
    plan = _payload("invalid_metric")
    plan["metrics"][1].update(patch)
    metric_plan = {"metrics": plan["metrics"], "fields": [f["name"] for f in plan["fields"]]}
    for path, payload in (("metrics", metric_plan), ("profiles", plan)):
        result = api.post(f"/api/{path}/plan-check", json=payload).json()
        assert not result["ok"]
        assert any(location in f["where"] and f["kind"] != "internal_error" for f in result["findings"])
    assert api.post("/api/profiles", json=plan).status_code == 400
    assert not (root / plan["name"]).exists()


@pytest.mark.parametrize(
    "target,patch",
    [
        ("section", {"id": " s_b "}),
        ("section", {"renderer": " table_section "}),
        ("section", {"metrics": [["m_branch"]]}),
        ("block", {"metric": " m_branch "}),
        ("block", {"type": "tabl"}),
        ("block", {"type": "findings", "items": [{"metric": "m_month"}]}),
        ("block", {"type": "catalog", "items": [{"metric": "absent"}]}),
        ("block", {"type": "findings", "items": [None]}),
    ],
)
def test_invalid_section_does_not_leave_a_profile(client, target, patch):
    api, root = client
    plan = _payload("invalid_section")
    section = plan["chapters"][0]["sections"][1]
    block = plan["sections"]["s_b"]["blocks"][0]
    (block if target == "block" else section).update(patch)
    check = api.post("/api/profiles/plan-check", json=plan).json()
    assert not check["ok"]
    finding = check["findings"][0]
    response = api.post("/api/profiles", json=plan)
    assert response.status_code == 400
    assert finding["where"] in response.json()["detail"]
    assert not (root / plan["name"]).exists()


def test_plan_round_trip_through_runtime(client):
    from terminator.analysis.metrics._query_plan import build_metric_definitions, order_metric_dependencies
    from terminator.config.profile import load_metric_requirements, load_report_spec, read_profile
    from terminator.render.table_section import render_table_section

    api, root = client
    plan = _payload("round_trip")
    del plan["fields"][0]["role"]
    plan["fields"][0]["alias"] = "分馆名称"
    plan["metrics"][1]["inputs"] = {"base": "m_month"}
    plan["chapters"][0]["sections"].pop(0)
    del plan["sections"]["s_m"]
    check = api.post("/api/profiles/plan-check", json=plan).json()
    assert check["ok"] and check["fields"][0]["role"] == "display"
    path = root / plan["name"]
    assert not path.exists()
    assert api.post("/api/profiles", json=plan).status_code == 200
    cfg = read_profile(str(path))
    assert cfg["data"]["field_aliases"]["分馆名称"] == "branch_name"
    assert cfg["metrics"]["metrics"] == check["metrics"]
    defs = build_metric_definitions(cfg["metrics"]["metrics"])
    assert order_metric_dependencies(load_metric_requirements(str(path)).ids, defs) == ("m_month", "m_branch")
    section = load_report_spec(str(path)).chapters[0].sections[0]
    result = {"metric_results": {"m_branch": {"items": [{"key": "北馆", "count": 17}]}}}
    rendered = render_table_section(result, {}, section, cfg["render"]["content_templates"])
    assert "北馆" in rendered and "17" in rendered


def test_published_api_includes_current_routes_and_plan_contracts(client):
    api, _ = client
    actual = api.get("/openapi.json").json()
    published = json.loads((Path(__file__).resolve().parents[1] / "web/openapi.json").read_text("utf-8"))
    for spec in (actual, published):
        assert "/api/profiles/plan-check" in spec["paths"]
        assert "/api/metrics/plan-check" in spec["paths"]
    assert {(path, method) for path, methods in actual["paths"].items() for method in methods} == {
        (path, method) for path, methods in published["paths"].items() for method in methods
    }
    for schema in ("ProfileCreateRequest", "PoolField", "ProfilePlanCheck", "MetricPlanCheck", "PlanFinding", "SourceCheck"):
        assert actual["components"]["schemas"][schema]["properties"].keys() == (
            published["components"]["schemas"][schema]["properties"].keys()
        )


def test_plan_alias_survives_editor_save_and_excel_import(client, tmp_path):
    import openpyxl

    from terminator.api.group_field import semantic_fields
    from terminator.config.profile import read_profile
    from terminator.data.field_pool import FieldPoolExcelAdapter, selected_fields

    api, root = client
    plan = _payload("alias_roundtrip")
    plan["fields"][0]["alias"] = "馆舍"
    assert api.post("/api/profiles", json=plan).status_code == 200
    path = root / plan["name"]
    for header in ("馆舍", "分馆", ""):
        data = read_profile(str(path))["data"]
        fields = semantic_fields(data)
        fields[0]["alias"] = header
        response = api.put("/api/profiles/alias_roundtrip/fields", json={"fields": fields})
        assert response.status_code == 200, response.text
        assert response.json()["fields"][0]["alias"] == header
        saved = read_profile(str(path))["data"]
        assert semantic_fields(saved)[0]["alias"] == header
        assert saved["field_roles"]["branch_name"] == "display"
        book = openpyxl.Workbook()
        book.active.append([header or "branch_name", "month_key"])
        book.active.append(["北馆", "2026-12"])
        file = tmp_path / "input.xlsx"
        book.save(file)
        frame = FieldPoolExcelAdapter(saved)._read(file, selected_fields(saved))
        assert frame["branch_name"].tolist() == ["北馆"]


def test_alias_cannot_shadow_a_later_column():
    from terminator.api.fields_io import normalize_fields

    with pytest.raises(ValueError, match="冲突"):
        normalize_fields([{"name": "a", "type": "string", "alias": "b"}, {"name": "b", "type": "string"}])


def test_plan_field_types_roundtrip(client, tmp_path):
    import openpyxl
    from terminator.api.fields_io import FIELD_TYPES
    from terminator.config.profile import read_profile
    from terminator.data.field_pool import FieldPoolExcelAdapter
    from terminator.data.importer import _build_es_mapping

    api, root = client
    plan = _payload("type_roundtrip")
    plan["fields"][0]["type"] = "keyword"
    plan["fields"] += [{"name": "f_" + t, "type": t} for t in (*FIELD_TYPES, "empty")]
    checked = api.post("/api/profiles/plan-check", json=plan).json()
    assert checked["ok"], checked["findings"]
    assert checked["fields"][-1]["type"] == "string"
    assert api.post("/api/profiles", json=plan).status_code == 200
    data = read_profile(str(root / plan["name"]))["data"]
    assert data["field_types"] == {f["name"]: f["type"] for f in checked["fields"]}
    props = _build_es_mapping(data["field_types"])["mappings"]["properties"]
    assert props["f_string_list"]["type"] == "keyword"
    assert props["f_boolean"]["type"] == "boolean"
    book = openpyxl.Workbook()
    book.active.append(data["required_fields"])
    sample = {"date": "2026-06-03", "datetime": "2026-06-03 12:34:00", "number": "7", "float": "1.25",
              "integer": "3", "boolean": "否", "string_list": "甲, 乙"}
    book.active.append([sample.get(f["type"], "北馆") for f in plan["fields"]])
    path = tmp_path / "typed.xlsx"
    book.save(path)
    _, rows = FieldPoolExcelAdapter(data).load(path)
    row = next(iter(rows))
    assert row["f_integer"] == 3 and row["f_float"] == 1.25
    assert row["f_date"] == "2026-06-03" and row["f_datetime"] == "2026-06-03T12:34:00"
    assert row["f_boolean"] is False and row["f_string_list"] == ["甲", "乙"]
    json.dumps(row, allow_nan=False)


def test_unknown_plan_field_type_is_not_saved(client):
    api, root = client
    plan = _payload("bad_type")
    plan["fields"][0]["type"] = "money"
    checked = api.post("/api/profiles/plan-check", json=plan).json()
    problem = next(f for f in checked["findings"] if f["kind"] == "bad_field_type")
    assert problem["where"] == "fields[0]" and "empty" not in problem["hint"]
    assert api.post("/api/profiles", json=plan).status_code == 422
    assert not (root / plan["name"]).exists()
