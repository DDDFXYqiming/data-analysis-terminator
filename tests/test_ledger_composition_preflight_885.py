"""Test explicit sheet dependencies through ZIP, preflight and official XLSX."""
from contextlib import closing
from copy import deepcopy
import csv
from pathlib import Path
from zipfile import ZipFile

from openpyxl import load_workbook
import pytest
import yaml

from terminator.render.xlsx_ledger import render_ledger
from tests.test_synthetic_inspection_857 import client_in, import_zip

LEFT, RIGHT, MERGED = "东馆候选", "西馆候选", "同册相似核对"
DIMENSIONS, SUMMARY = "similar_dimension_rows", "similar_review_summary"
PROFILE = "library885"


def fixture(*, first_only=True, compose=True):
    fields = dict(id="keyword", day="date", region_a="keyword", region_b="keyword", grid="keyword",
                  topic_a="keyword", topic_b="keyword", note_a="text", note_b="text")
    metrics, ledgers = [], {}

    for key, only, title in (("a", first_only, LEFT), ("b", not first_only, RIGHT)):
        metric = {
            "id": "review_" + key, "module": "duplicate_groups",
            "province_field": "region_" + key, "grid_field": "grid", "theme_field": "topic_" + key,
            "content_field": "note_" + key, "record_field": "id", "time_field": "day",
            "min_chars": 1, "similarity_threshold": .75,
            "duplicate_similar_summary": True, "duplicate_similar_budgeted": True,
            "duplicate_similar_spill": True, "duplicate_similar_summary_only": only,
        }
        metrics.append(metric)
        ledgers[key] = {"metric": metric["id"], "sheets": [{
            "sheet_name": title, "rows": DIMENSIONS, "columns": [
                {"key": "province", "label": "分馆"}, {"key": "theme", "label": "借阅主题"},
                {"key": "candidate_pairs", "label": "候选对", "unit": "对"},
            ],
        }, {
            "sheet_name": title + "概要", "rows": SUMMARY,
            "columns": [{"key": "candidate_pairs", "label": "候选对"}],
        }]}
    cfg = {
        "data": {"engine": "duckdb", "adapter": "field_pool", "date_field": "day",
                 "field_types": fields, "required_fields": list(fields), "identity_fields": ["id"]},
        "metrics": {"metrics": metrics},
        "report": {"title": "合成借阅相似核对", "chapters": [{"id": "library", "title": "借阅核对",
                   "sections": [{"id": "start", "title": "候选说明", "renderer": "table_section",
                                 "metrics": ["review_a"]}]}],
                   "outputs": {"markdown": [{"key": "main", "filename": "library.md"}]}},
        "render": {"ledger_directory": True, "ledgers": ledgers, "content_templates": {"sections": {
            "start": {"blocks": [{"type": "text", "text": "候选只供复查，不能作为实际核减。"}]},
        }}},
    }
    if compose:
        ledgers["compose"] = {"metric": "review_a", "sheets": [{
            "sheet_name": MERGED, "rows": "__composed__", "columns": deepcopy(ledgers["a"]["sheets"][0]["columns"]),
            "compose": {"sources": [LEFT, RIGHT], "duplicates": "keep"},
        }, {
            "sheet_name": MERGED+"概要", "rows": "__composed__", "columns": [{"key": "candidate_pairs", "label": "候选对"}],
            "compose": {"sources": [LEFT+"概要", RIGHT+"概要"], "duplicates": "keep"},
        }]}
    return cfg


def write_zip(path, cfg):
    with ZipFile(path, "w") as archive:
        for name, part in cfg.items():
            archive.writestr(f"{PROFILE}/{name}.yaml", yaml.safe_dump(part, allow_unicode=True))


def write_csv(p, *, left=True, right=True):
    with p.open("w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f)
        w.writerow(fixture()["data"]["required_fields"])
        for i, suffix in enumerate("xy", 1):
            w.writerow((f"LIB{i}", "2026-12-01", "东馆", "西馆", "007", "借阅", "归还",
                        "借阅合成候选-长正文" + suffix if left else "",
                        "归还合成候选-长正文" + suffix if right else ""))


def official(client, profile, destination):
    from tests.test_text_import_876 import confirm
    from time import sleep
    from urllib.parse import quote
    from uuid import uuid4

    revision = client.get(f"/api/profiles/{profile}").raise_for_status().json()["revision"]
    receipt = confirm(client, {"kind": "generate", "profile": profile, "requestId": uuid4().hex, "revision": revision})
    job = receipt["result"]["jobId"]
    for _ in range(300):
        state = client.get(f"/api/reports/jobs/{job}").raise_for_status().json()
        if state["status"] not in ("queued", "running"):
            break
        sleep(.05)
    assert state["status"] == "done", state.get("error") or state
    filename = next(item["name"] for item in state["outputs"] if item["name"].endswith(".xlsx"))
    destination.write_bytes(client.get(f"/api/reports/jobs/{job}/files/{quote(filename)}").raise_for_status().content)
    print(f"library885 job={job}, XLSX 200")
    return state


def read_merged(path):
    with closing(load_workbook(path, data_only=True)) as b:
        return list(b[MERGED].values)[1:]


@pytest.mark.parametrize("first_only", [True, False])
def test_real_zip_save_preflight_and_official_workbook(tmp_path, monkeypatch, first_only):
    filepath = tmp_path/f"{PROFILE}.zip"
    parts = fixture(first_only=first_only)
    write_zip(filepath, parts)
    api = f"/api/profiles/{PROFILE}"
    with client_in(tmp_path, monkeypatch) as client:
        import_zip(client, filepath)
        assert client.get(f"{api}/metric-check").json()["status"] == "passed"
        ledgers = parts["render"]["ledgers"]
        ledgers["compose"]["sheets"][0]["columns"].reverse()
        client.put(f"{api}/ledgers", json={"ledgers": ledgers, "replace": True}).raise_for_status()
        got = client.get(f"{api}/ledgers").raise_for_status().json()["ledgers"]
        assert next(x for x in got if x["key"] == "compose")["sheets"][0]["rows"] == "__composed__"
        for index, (l, r, want) in enumerate((
            (True, True, [(1, "借阅", "东馆", LEFT, 1), (1, "归还", "西馆", RIGHT, 1)]),
            (False, True, [(1, "归还", "西馆", RIGHT, 1)]),
            (False, False, []),
        ) if first_only else ((True, True, [(1, "借阅", "东馆", LEFT, 1), (1, "归还", "西馆", RIGHT, 1)]),)):
            src, xlsx = tmp_path/f"data{index}.csv", tmp_path/f"saved{index}.xlsx"
            write_csv(src, left=l, right=r)
            client.post(f"{api}/import?recreate=true", files={"file": (src.name, src.read_bytes())}).raise_for_status()
            assert client.get(f"{api}/metric-check").json()["status"] == "passed"
            official(client, PROFILE, xlsx)
            assert read_merged(xlsx) == want
            with closing(load_workbook(xlsx, data_only=True)) as b:
                assert list(b[MERGED+"概要"].values)[1:] == [(int(l), LEFT+"概要", 1), (int(r), RIGHT+"概要", 1)]


@pytest.mark.parametrize("failure,reason", [("forged", "仅用于"), ("missing", "找不到"),
                   ("disabled", "未计算"), ("column", "缺少共同字段"), ("unit", "单位")])
def test_same_configuration_is_rejected_in_save_zip_and_preflight(tmp_path, monkeypatch, failure, reason):
    from terminator.api.profiles_io import write_profile
    from terminator.config.profile import clear_profile_caches

    original = fixture()
    target = tmp_path/"profiles"/PROFILE
    target.mkdir(parents=True)
    from terminator.data import dataset

    binding = {"dataset_id": dataset.new_id()}
    write_profile(target, {**original, "data": {**original["data"], **binding}})
    bad = deepcopy(original)
    ledgers = bad["render"]["ledgers"]
    output = ledgers["compose"]["sheets"][0]
    if failure == "forged":
        output.pop("compose")
    elif failure == "missing":
        output["compose"]["sources"][1] = "不存在的源表"
    elif failure == "disabled":
        ledgers["a"]["sheets"][0]["rows"] = "similar_rows"
    elif failure == "column":
        ledgers["b"]["sheets"][0]["columns"].pop()
    else:
        ledgers["b"]["sheets"][0]["columns"][-1]["unit"] = "条"
    suffix = tmp_path/"invalid.zip"
    write_zip(suffix, bad)
    with client_in(tmp_path, monkeypatch) as client:
        rejected = client.put(f"/api/profiles/{PROFILE}/ledgers", json={"ledgers": ledgers, "replace": True})
        assert rejected.status_code == 400 and reason in rejected.json()["detail"], rejected.text
        rejected = client.post("/api/profile-import/check", files={"files": (suffix.name, suffix.read_bytes())},
                               data={"name": "badzip"})
        assert rejected.is_success and any(f["level"] == "error" and reason in str(f) for f in rejected.json()["findings"]), rejected.text
        write_profile(target, {**bad, "data": {**bad["data"], **binding}})  # externally saved old configuration
        clear_profile_caches()
        rejected = client.get(f"/api/profiles/{PROFILE}/metric-check").raise_for_status().json()
        assert rejected["status"] == "blocked"
        assert any(f["kind"] == "invalid_ledger_composition" and reason in f["message"] for f in rejected["findings"])


@pytest.mark.parametrize("kind", ["partial", "denied", "summary_partial", "unavailable", "mock"])
def test_runtime_never_publishes_unverified_source_as_empty(tmp_path, kind):
    cfg = fixture()
    row = {"province": "东馆", "theme": "借阅", "candidate_pairs": 1}
    data = {m: {DIMENSIONS: [row.copy()], SUMMARY: [{"candidate_pairs": 1}],
                "rowset_coverage": {DIMENSIONS: "complete"}, "similar_review": {"status": "ok"}}
            for m in ("review_a", "review_b")}
    bad = data["review_b"]
    if kind in ("partial", "denied", "unavailable"):
        bad[DIMENSIONS] = []
        bad["rowset_coverage"][DIMENSIONS] = kind
    elif kind == "mock":
        bad["mock"] = True
    else:
        bad["similar_review"]["status"] = "partial"
    xlsx = tmp_path/"denied.xlsx"
    with pytest.raises(ValueError, match=RIGHT):
        render_ledger({"metric_results": data}, cfg["render"], xlsx, full_profile=cfg)
    assert not xlsx.exists()


def test_joint_duplicate_params_roundtrip_and_official_workbook(tmp_path, monkeypatch):
    params = {
        "duplicate_joint_review": True, "duplicate_joint_fragment": "温度",
        "duplicate_joint_short_max": 3, "duplicate_joint_public_regions": ["公开一站"],
        "duplicate_joint_public_themes": ["设备温度"],
    }
    fields = {"id": "keyword", "day": "date", "period": "keyword", "station": "keyword",
              "device": "keyword", "machine": "keyword", "label": "keyword", "body": "text"}
    parts = fixture(compose=False)
    parts["data"]["field_types"] = fields
    parts["data"]["required_fields"] = list(fields)
    parts["metrics"]["metrics"] = [{
        "id": "review_a", "module": "duplicate_groups", "duplicate_key": "province_grid_raw",
        "duplicate_theme_attribution": True, "duplicate_month_field": "period",
        "province_field": "station", "grid_field": "device", "object_field": "machine",
        "theme_field": "label", "content_field": "body", "record_field": "id", "time_field": "day",
        "min_chars": 1, **params,
    }]
    parts["render"]["ledgers"] = {"joint": {"metric": "review_a", "sheets": [
        {"sheet_name": "站点", "rows": "exact_joint_province_rows",
         "columns": [{"key": key, "label": key} for key in ("province", "observed", "eligible", "monthly_leave_one")]},
        {"sheet_name": "标签命中", "rows": "exact_joint_theme_rows",
         "columns": [{"key": key, "label": key} for key in ("province", "theme", "involved", "fragment_hits", "short_hits")]},
    ]}}
    archive = tmp_path / f"{PROFILE}.zip"
    write_zip(archive, parts)
    records = tmp_path / "temperature.csv"
    with records.open("w", encoding="utf-8-sig", newline="") as stream:
        csv.writer(stream).writerows([list(fields),
            ["test1", "2026-12-03", "2026-12", "公开一站", "合成网格", "合成设备", "设备温度", "温度高"],
            ["test2", "2026-12-04", "2026-12", "公开一站", "合成网格", "合成设备", "设备温度", "温度高"],
        ])

    def check(client, path, name):
        return client.post("/api/profile-import/check", files={"files": (path.name, path.read_bytes())},
                           data={"name": name}).raise_for_status().json()["findings"]

    with client_in(tmp_path, monkeypatch) as client:
        findings = check(client, archive, PROFILE)
        assert not any(f["level"] == "error" or any(key in f["location"] for key in params) for f in findings), findings
        wrong = deepcopy(parts)
        unknown = "duplicate_joint_fragment_typo"
        wrong["metrics"]["metrics"][0][unknown] = wrong["metrics"]["metrics"][0].pop("duplicate_joint_fragment")
        bad = tmp_path / "bad.zip"
        write_zip(bad, wrong)
        assert any(f["level"] == "warning" and unknown in f["location"] and "不认" in f["message"]
                   for f in check(client, bad, "badzip"))
        import_zip(client, archive)
        api = f"/api/profiles/{PROFILE}"
        saved = client.get(api).raise_for_status().json()["parts"]["metrics"]["metrics"][0]
        assert {key: saved[key] for key in params} == params
        client.post(f"{api}/import?recreate=true", files={"file": (records.name, records.read_bytes())}).raise_for_status()
        assert client.get(f"{api}/metric-check").raise_for_status().json()["status"] == "passed"
        xlsx = tmp_path / "joint.xlsx"
        official(client, PROFILE, xlsx)
        with closing(load_workbook(xlsx, data_only=True)) as book:
            assert list(book["站点"].values)[1:] == [("公开一站", 2, 2, 1)]
            assert list(book["标签命中"].values)[1:] == [("公开一站", "设备温度", 2, 2, 2)]
            assert not any(value == "温度高" for sheet in book for row in sheet.values for value in row)


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("--ordinary-first", action="store_true")
    parser.add_argument("--source-sheets-only", action="store_true")
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=False)
    write_zip(args.output/f"{PROFILE}.zip", fixture(first_only=not args.ordinary_first, compose=not args.source_sheets_only))
    write_csv(args.output/"initial.csv")
