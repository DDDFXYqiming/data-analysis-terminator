import importlib
import json
import shutil
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from scripts.seed_monthly_analysis_sample import PROFILE, ROOT, install
from terminator.analysis.metrics.result_contract import describe
from terminator.analysis.metrics.standalone.classification_review import configuration
from terminator.api.profiles_io import write_profile
from terminator.config.profile import read_profile
from terminator.data.link_sources import auxiliary_at_version

APP = importlib.import_module("terminator.api.app")
HEAD = "账期,地区,人员,标准名称,规则编码,建议分类\n"
V1 = HEAD + ("202601,北区,10,北区,A01,设备检修\n"
             "2026-01,南区,10,南区,A01,入口引导\n"
             "2026-02,北区,20,北区,A01,\n"
             "2026-03,北区,20,北区,X01,不得跨期用于查询\n")
V2 = HEAD + ("2026-01,北区,10,北区,A01,入口引导\n"
             "2026-01,南区,10,南区,A01,入口引导\n"
             "2026-01,南区,10,南区,A01,入口引导\n"
             "2026-02,北区,20,北区,A01,设备检修\n"
             "202602,北区,20,北区,A01,入口引导\n")


@pytest.fixture
def workspace(monkeypatch, tmp_path: Path):
    root = tmp_path / "profiles"
    path = root / PROFILE
    shutil.copytree(ROOT / "profiles" / PROFILE, path)
    install(path)
    monkeypatch.setattr(APP, "PROFILES_DIR", root)
    monkeypatch.setattr(APP, "REPO_ROOT", tmp_path)
    return path, read_profile(str(path))


def _metric(cfg):
    return next(m for m in cfg["metrics"]["metrics"] if m["module"] == "classification_review")


def test_real_versioned_source_and_uncertainty_states(workspace):
    path, cfg = workspace
    metric = _metric(cfg)
    # The new module must invalidate its own pin, independently of the existing personnel calculation.
    next(row for row in cfg["metrics"]["metrics"] if row["id"]=="personnel_pinned").pop("lookup_auxiliary_version")
    write_profile(path, {"metrics":cfg["metrics"]})
    route = f"/api/profiles/{PROFILE}/linked-sources/auxiliary"

    with TestClient(APP.create_app()) as client:
        def run(request=metric):
            resp = client.post("/api/metrics/preview", json={"profile": PROFILE, "metric": request})
            assert resp.is_success and resp.json()["mock"] is False, resp.text
            return resp.json()["data"]

        def upload(body, version):
            res = client.post(route, data={"expected_version": version}, files={"file": ("fixture.csv", body.encode(),"text/csv")})
            assert res.is_success,res.text

        absent = run()
        assert absent["status"] == "missing_source" and absent["candidates"] is None
        upload(V1, 0)
        first = run()
        assert (first["totalRows"], first["candidates"], first["matched"], first["unmatched"], first["unmapped"]) == (7,2,1,1,3)
        assert first["flowRows"] == [{"period":"2026-01","original":"入口引导","suggested":"设备检修","count":2}]
        assert all(row["sourceRow"] >= 1 and row["dictionaryRows"] == "1" for row in first["candidateRows"])
        assert "公共设备状态查询" not in str(first) and "不得跨期用于查询" not in str(first)
        assert all("record_id" not in row and "content" not in row for row in first["reviewRows"])
        limited = run({**metric, "review_limit": 1})
        assert (limited["candidates"], len(limited["candidateRows"])) == (2, 1)
        assert set(limited["truncatedRowSets"]) == {"candidateRows", "reviewRows"}
        shape = describe("classification_review", metric)
        assert set(first["summaryRows"][0]) == set(shape["rowSets"]["summaryRows"])
        assert set(first["candidateRows"][0]) == set(shape["rowSets"]["candidateRows"])

        upload(V2, 1)
        second = run()
        assert (second["mainVersion"], second["auxVersion"], second["candidates"], second["matched"],
                second["conflicts"], second["duplicateRules"], second["unmatched"]) == (1,2,0,2,3,1,1)
        assert second["candidateRows"] == [] and second["flowRows"] == []
        pin = {**metric, "review_aux_version": 1}
        assert run(pin)["candidateRows"] == first["candidateRows"]
        modified = client.post(f"/api/profiles/{PROFILE}/metrics",json={
            "id":metric["id"], "module":metric["module"], "expected_metric":json.dumps(metric),
            "params":{"review_aux_version":1},
        })
        assert modified.status_code == 201,modified.text
        before = client.get("/api/reports/preview",params={"profile":PROFILE,"refresh":True})
        assert before.is_success and "分类差异" in before.text
        snap = auxiliary_at_version(path, cfg["data"], 1)
        snap.path.rename(snap.path.with_suffix(".unavailable"))
        reused = client.get("/api/reports/preview",params={"profile":PROFILE,"refresh":False,"structure":True,"reuse":True})
        assert reused.is_success and not reused.json().get("previewReused"),reused.text
        missing = run(pin)
        assert missing["status"] == "version_unavailable" and missing["auxVersion"] is None and missing["candidates"] is None


def test_existing_personnel_dictionary_does_not_break_new_section(workspace):
    _, cfg = workspace
    with TestClient(APP.create_app()) as client:
        resp = client.post(f"/api/profiles/{PROFILE}/linked-sources/auxiliary",data={"expected_version":0},files={
            "file":("old.csv","账期,地区,人员,标准名称\n2026-01,北区,10,北区\n".encode(),"text/csv"),
        })
        assert resp.is_success,resp.text
        response = client.post("/api/metrics/preview",json={"profile":PROFILE,"metric":_metric(cfg)})
        assert response.is_success and response.json()["data"]["status"] == "missing_columns",response.text


@pytest.mark.parametrize("change",[
    {"review_dict_keys":["地区"]}, {"review_main_keys":["period","region"]}, {"review_expected_column":"账期"},
    {"review_aux_version":0}, {"review_include_value":None},
])
def test_invalid_bindings_do_not_convert_into_zero_candidates(change):
    original = _metric(read_profile(str(ROOT/"profiles"/PROFILE)))
    with pytest.raises(ValueError):
        configuration({**original, **change})


def test_existing_authorization_filter_limits_the_same_dictionary_comparison(workspace):
    path, cfg = workspace
    data = {**cfg["data"], "row_filters": [{"field": "region", "op": "eq", "value": "南区"}]}
    write_profile(path, {"data": data})
    with TestClient(APP.create_app()) as client:
        upload = client.post(f"/api/profiles/{PROFILE}/linked-sources/auxiliary", data={"expected_version":0},
                             files={"file":("scope.csv", V1.encode(),"text/csv")})
        assert upload.is_success,upload.text
        result = client.post("/api/metrics/preview",json={"profile":PROFILE,"metric":_metric(cfg)})
        assert result.is_success,result.text
        value = result.json()["data"]
        assert value["totalRows"] == 1 and value["matched"] == 1 and value["candidates"] == 0
        assert not value["candidateRows"] and not value["flowRows"]
