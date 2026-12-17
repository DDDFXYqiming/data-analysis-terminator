from terminator.analysis.metrics.standalone.subcategory_regions import Module
from terminator.api.modules import module_schema
from terminator.config.schema import MetricDefinition


def test_registered_region_form_requires_category_and_province_but_not_parent():
    schema = module_schema("subcategory_regions")
    assert schema["execution"] == "elasticsearch"
    assert not schema["requires_llm"] and not schema["upstream_inputs"]
    params = {item["key"]: item for item in schema["params"]}
    assert {key for key, p in params.items() if p["required"]} == {"field", "province_field"}
    assert params["parent_field"]["type"] == "string"
    assert params["size"]["default"] == 50
    assert params["top_n"]["default"] == 3
    assert params["province_size"]["default"] == 10
    assert all(params[key]["fieldType"] == "not_datetime"
               for key in ("field", "parent_field", "province_field"))
    assert params["base_filter"]["type"] == "object"
    assert params["base_filter"]["formOmitChangesShape"] is True
    assert "沿用方案统计范围" in params["base_filter"]["formOmit"]
    assert all(p["type"] in {"string", "integer"} or p.get("formOmit") for p in params.values())


def test_form_defaults_do_not_change_legacy_query_or_custom_filters():
    module = Module()
    inherited = {"bool": {"filter": [{"term": {"eligible": True}}, {"term": {"month": "202606"}}]}}
    extra = {"term": {"queue": "returns"}}
    context = {"query": inherited}
    saved = MetricDefinition(id="legacy", module=module.module,
                             params={"field": "category", "province_field": "province", "base_filter": extra})
    legacy = module.build_query(saved, context)
    assert legacy["query"] == {"bool": {"must": [inherited, extra]}}
    assert legacy["aggs"]["legacy"]["terms"]["size"] == 15
    new = MetricDefinition(id="new_metric", module=module.module, params={
        "field": "category", "parent_field": "parent", "province_field": "province",
        "size": 50, "province_size": 10, "top_n": 3})
    fresh = module.build_query(new, context)
    assert fresh["query"] == inherited
    assert fresh["aggs"]["new_metric"]["multi_terms"] == {
        "terms": [{"field": "parent"}, {"field": "category"}], "size": 50}


def test_create_does_not_write_an_invalid_or_scope_restricted_definition(tmp_path, monkeypatch):
    import importlib

    import yaml
    from fastapi.testclient import TestClient

    service = importlib.import_module("terminator.api.app")
    monkeypatch.setattr(service, "PROFILES_DIR", tmp_path)
    profile = tmp_path / "province_examples"
    profile.mkdir()
    data = profile / "data.yaml"
    metrics = profile / "metrics.yaml"
    (profile / "report.yaml").write_text("title: 合成档案\n", encoding="utf-8")
    (profile / "render.yaml").write_text("{}\n", encoding="utf-8")
    metrics.write_text("metrics: []\n", encoding="utf-8")
    original = metrics.read_bytes()
    cfg = {"adapter": "excel", "es_index": "synthetic_560",
           "field_types": {"category": "keyword", "province": "keyword"}}
    data.write_text(yaml.safe_dump({**cfg, "row_filters": [{"field": "category", "op": "eq", "value": "测试"}]}))
    url = "/api/profiles/province_examples/metrics"
    definition = {"id": "verified_regions", "module": "subcategory_regions",
                  "params": {"field": "category", "province_field": "province"}}
    client = TestClient(service.app)
    restricted = client.post(url, json=definition)
    assert restricted.status_code == 400 and "行级限制" in restricted.json()["detail"]
    assert metrics.read_bytes() == original

    data.write_text(yaml.safe_dump(cfg))
    for errors in ({"province_field": ""}, {"size": 0}, {"top_n": True}, {"province_size": 2.5}):
        malformed = client.post(url, json={**definition, "params": {**definition["params"], **errors}})
        assert malformed.status_code == 400, malformed.text
        assert metrics.read_bytes() == original

    revision_url = "/api/profiles/province_examples"
    before = client.get(revision_url).json()["revision"]
    created = client.post(url, json=definition)
    assert created.headers["X-DAT-Revision-Before"] == before
    after = created.headers["X-DAT-Revision-After"]
    assert after != before and after == client.get(revision_url).json()["revision"]
    assert created.status_code == 201, created.text
    assert yaml.safe_load(metrics.read_text())["metrics"] == [
        {"id": "verified_regions", "module": "subcategory_regions", **definition["params"]},
    ]


    real_append = service._append_metric

    def concurrent_render_change(target, req):
        written = real_append(target, req)
        (target / "render.yaml").write_text("notice: Newly changed outside this write\n", encoding="utf-8")
        return written

    monkeypatch.setattr(service, "_append_metric", concurrent_render_change)
    conflicted = client.post(url, json={**definition, "id": "second_metric"})
    assert conflicted.status_code == 201, conflicted.text
    assert "X-DAT-Revision-Before" not in conflicted.headers
    assert "X-DAT-Revision-After" not in conflicted.headers
    assert yaml.safe_load(metrics.read_text())["metrics"][-1]["id"] == "second_metric"
    assert "Newly changed outside" in (profile / "render.yaml").read_text()


    def concurrent_metrics_before_staging(target, req):
        old = yaml.safe_load(metrics.read_text())
        old["metrics"].append({"id": "from_other_tab", "module": "count_total"})
        # Simulate another worker or direct file writer: the HTTP middleware
        # serializes mutations within one app, but not writes to this shared path.
        assert service.profiles_io.write_profile(target, {"metrics": old}) == ["metrics.yaml"]
        return real_append(target, req)

    monkeypatch.setattr(service, "_append_metric", concurrent_metrics_before_staging)
    conflicted = client.post(url, json={**definition, "id": "third_metric"})
    assert conflicted.status_code == 201, conflicted.text
    assert "X-DAT-Revision-Before" not in conflicted.headers
    assert "X-DAT-Revision-After" not in conflicted.headers
    assert [m["id"] for m in yaml.safe_load(metrics.read_text())["metrics"]][-2:] == ["from_other_tab", "third_metric"]
