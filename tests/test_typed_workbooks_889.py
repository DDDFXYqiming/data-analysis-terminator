"""Run two synthetic report entry points and compare the actual numeric XLSX and Word."""
from collections import Counter
from contextlib import closing
from copy import deepcopy
from io import BytesIO
import json
from pathlib import Path
from time import monotonic, sleep
from urllib.parse import quote
from uuid import uuid4

from docx import Document
from openpyxl import load_workbook
import pytest

from scripts import seed_typed_workbooks_889 as sample
from terminator.analysis.metrics.result_contract import composition_fields, describe
from terminator.analysis.metrics.standalone import governance_actions as governance
from terminator.analysis.portable import AnalysisSpec
from terminator.analysis.portable.query import bind
from terminator.analysis.portable.statistics import _matcher
from tests.test_synthetic_inspection_857 import client_in, import_zip, upload_batch
from tests.test_text_import_876 import confirm


def detail(client, path):
    return client.get(path).raise_for_status().json()


def formal(client, api, archive, *, unavailable=False):
    profile = api.rsplit("/", 1)[-1]
    assert detail(client, api + "/metric-check")["status"] == "passed"
    revision = detail(client, api)["revision"]
    done = confirm(client, {"kind": "generate", "profile": profile,
                            "requestId": uuid4().hex, "revision": revision})
    job = done["result"]["jobId"]
    endpoint = f"/api/reports/jobs/{job}"
    start = monotonic()
    while True:
        status = detail(client, endpoint)
        if status["status"] not in ("queued", "running") or monotonic()-start > 40:
            break
        sleep(.05)
    if unavailable:
        assert status["status"] == "error" and not status["outputs"], status
        assert "不能导出全部返回行" in status.get("error", ""), status
        print(f"{profile} authorization stopped job {job} without publishing Word or XLSX")
        return
    assert status["status"] == "done", status.get("error") or status
    archive.mkdir()
    outputs = {}
    for item in status["outputs"]:
        name = item["name"]
        ext = Path(name).suffix
        if ext in (".xlsx", ".docx"):
            body = client.get(f"{endpoint}/files/{quote(name)}").raise_for_status().content
            (archive/f"formal{ext}").write_bytes(body)
            outputs[ext] = body
    print(f"{profile} {archive.name}: job {job} downloaded Word + XLSX")
    return load_workbook(BytesIO(outputs[".xlsx"])), Document(BytesIO(outputs[".docx"]))


def word_table(document, col):
    rows = [tuple(c.text for c in row.cells) for table in document.tables for row in table.rows]
    assert any(col in row for row in rows), rows
    return rows


def send_dictionary(client, api, path, version, source=None, *, denied=False):
    selection = {"mode": "classification", "title": "合成展览字典", "expected": version-1,
                 "mapping": dict(zip(sample.DICT_FIELDS, sample.DICT_FIELDS)), "confirmed": True}
    if source is not None:
        selection["source"] = source
    sent = {"file": (path.name, path.read_bytes())}
    route = api + "/auxiliary-evidence/version"
    req = {"selection": json.dumps(selection)}
    reviewed = client.post(route, data=req, files=sent)
    if denied:
        assert reviewed.status_code == 400 and "业务键重复" in reviewed.json()["detail"], reviewed.text
        return reviewed.json()["detail"]
    token = reviewed.raise_for_status().json()["review"]["token"]
    receipt = client.post(route, data={**req, "token": token}, files=sent).raise_for_status().json()["saved"]
    assert receipt["version"] == version and (source is None or receipt["id"] == source)
    return receipt["id"]


def save_metrics(client, api, metrics):
    client.put(api, json={"parts": {"metrics": {"metrics": metrics}},
                         "expectedRevision": detail(client, api)["revision"]}).raise_for_status()
    assert detail(client, api)["parts"]["metrics"]["metrics"] == metrics


def test_catalog_assembled_without_text_casting(tmp_path, monkeypatch):
    data = tmp_path / "fixtures"
    sample.generate(data)
    with client_in(tmp_path, monkeypatch) as client:
        api = f"/api/profiles/{sample.CATALOG}"
        import_zip(client, data/f"{sample.CATALOG}.zip")
        upload_batch(client, api, data/"exhibits.csv")
        assert "第 7 条" in send_dictionary(client, api, data/"dictionary-conflict.csv", 1, denied=True)
        source = send_dictionary(client, api, data/"dictionary-v1.csv", 1)
        independent = Counter()
        for _, period, hall, code, kind, tag in sample.catalog_records():
            if kind == "exhibit":
                independent[period, hall, code, "all"] += 1
                independent[period, hall, code, "tag"] += tag == "featured"

        def verify(version):
            save_metrics(client, api, sample.catalog(source, version)["metrics"]["metrics"])
            book, doc = formal(client, api, tmp_path/f"catalog-v{version}")
            with closing(book):
                tab = book[sample.CLASS_SHEET]
                rows = list(tab.values)[1:]
                want = [("乙馆","007"), ("甲馆","007"), ("甲馆","009"), ("丙馆","007")]
                if version == 1:
                    want.append(("丁馆", "008"))
                assert [(row[1],row[2]) for row in rows] == [*want, ("甲馆","001")]
                assert all(row[0] == "2026-03" for row in rows)
                by_key = {(r[1],r[2]): r[3:] for r in rows}
                suffix = "（新版）" if version == 2 else ""
                assert by_key["甲馆","007"] == ("甲馆的织品"+suffix, 1234, 617, .5, "有本期事实", version)
                assert by_key["乙馆","007"] == ("乙馆的陶器"+suffix, 1, 0, 0, "有本期事实", version)
                assert by_key["甲馆","009"][1:5] == (0, 0, None, "有本期事实")
                assert by_key["丙馆","007"][1:5] == (None, None, None, "未观察到该键")
                assert by_key["甲馆","001"][:5] == (None, 1, 0, 0, "未维护字典")
                assert all(tab.cell(3, col).data_type == "n" for col in (5, 6, 7))
                assert tab["C3"].value == "007" and tab["C3"].data_type == "s" and tab["D3"].data_type == "s"
                for period, hall, code, _, count, featured, *_ in rows:
                    if count is not None:
                        assert (count, featured) == (independent[period,hall,code,"all"], independent[period,hall,code,"tag"])
                audit = book["数字勾稽"]
                reference_values = [r[3] for r in list(book["已报计数核对"].values)[1:]]
                assert audit["B2"].value == sum(reference_values) == sum(n for k,n in independent.items() if k[-1]=="all") == 1236
                assert audit["C2"].value == "=SUM('已报计数核对'!$D$2:$D$5)"
                assert any(sample.CLASS_SHEET in row for row in book["目录"].values)
            seen = word_table(doc,"全量数")
            assert any("甲馆的织品"+suffix in row and "1,234" in row and "617" in row and "50%" in row for row in seen), seen
            assert any("已接到零事项回执" in row and "0" in row for row in seen)
            assert any("未观察到该键" in row for row in seen)
            assert not any("仅二月生效的旧码" in row for row in seen)

        verify(1)
        send_dictionary(client, api, data/"dictionary-v2.csv", 2, source)
        verify(2)

        # Independently represent a deployment narrowing this profile's grant.
        # The web save API is intentionally not authorized to edit row_filters.
        from terminator.api.profiles_io import write_profile
        from terminator.config.profile import clear_profile_caches

        parts = detail(client, api)["parts"]["data"]
        narrowed = {**parts, "row_filters": [sample.eq("hall", "乙馆")]}
        assert client.put(api, json={"parts": {"data": narrowed}}).status_code == 400
        write_profile(tmp_path/"profiles"/sample.CATALOG, {"data": narrowed})
        clear_profile_caches()
        denied = client.get(api+f"/auxiliary-evidence/version/{source}/2", params={"mode": "classification"})
        assert denied.status_code == 400 and "rows" not in denied.json()
        checked = client.post("/api/metrics/preview", json={
            "profile": sample.CATALOG, "metric": sample.catalog(source, 2)["metrics"]["metrics"][3],
        }).raise_for_status().json()
        assert not checked["mock"] and checked["data"]["status"] == "missing_source" and checked["data"]["rows"] == []
        formal(client, api, tmp_path/"catalog-restricted", unavailable=True)


def independent_actions(rows, reverse=False):
    target = {"calibrate": [], "review": []}
    independent = Counter()
    overlap = 0
    for _, period, _serial, station, device, tag, note in rows:
        matches = ["calibrate"] if "校准" in note else []
        if tag == "待复查":
            matches.append("review")
        independent.update(matches)
        overlap += len(matches) == 2
        if matches:
            target[matches[-1] if reverse else matches[0]].append((station, device, note, period))
    result = {}
    for label, records in target.items():
        whole = len(records) - len({r[:3] for r in records})
        monthly = len(records) - len(set(records))
        result[label] = (independent[label], len(records), whole, monthly,
                         monthly * (.5 if label == "calibrate" else .25), len(records), None)
    return result, (len(rows), sum(len(r) for r in target.values()), overlap, "未接入", None)


def test_ordered_governance_uses_original_authorized_rows(tmp_path, monkeypatch):
    data = tmp_path/"fixtures"
    sample.generate(data)
    api = f"/api/profiles/{sample.DEVICES}"
    with client_in(tmp_path, monkeypatch) as client:
        import_zip(client, data/f"{sample.DEVICES}.zip")
        upload_batch(client, api, data/"devices.csv")
        assert independent_actions(sample.DEVICE_INITIAL)[0] == {
            "calibrate": (4,4,2,1,.5,4,None), "review": (5,2,1,1,.25,2,None),
        }
        def verify(label, rows, reverse=False):
            expected, sum_row = independent_actions(rows, reverse)
            book, doc = formal(client, api, tmp_path/label)
            with closing(book):
                assert {r[0]:r[2:] for r in list(book[sample.ACTION_SHEET].values)[1:]} == expected
                assert list(book[sample.SUMMARY_SHEET].values)[1] == sum_row
                assert book[sample.ACTION_SHEET]["G2"].data_type == "n"
                assert not any(isinstance(v,str) and ("TEST-" in v or v == "例行校准")
                               for sh in book for row in sh.values for v in row)
            seen = word_table(doc,"全期留一余量")
            for idx,(key, numbers) in enumerate(expected.items()):
                assert any(key == line[0] and tuple(map(int,line[2:6])) == numbers[:4]
                           for line in seen if line and line[0] == key), (idx, seen, expected)
            assert any("未接入" in line for line in seen)
            assert all("TEST-" not in cell for line in seen for cell in line)

        verify("device-initial", sample.DEVICE_INITIAL)
        save_metrics(client, api, [sample.governance(reverse=True)])
        verify("device-priority", sample.DEVICE_INITIAL, True)
        upload_batch(client, api, data/"devices-append.csv")
        verify("device-appended", [*sample.DEVICE_INITIAL,*sample.DEVICE_APPEND], True)

        missing = tmp_path/"missing-serial.csv"
        sample.write_csv(missing, sample.equipment()["data"]["required_fields"],
                         [("2026-05-07", "2026-05", "", "甲站", "设备 07", "待复查", "例行校准")])
        upload_batch(client, api, missing)
        checked = client.post("/api/metrics/preview", json={"profile": sample.DEVICES, "metric": sample.governance()})
        assert checked.status_code == 400 and "标识" in checked.json()["detail"], checked.text


def test_literal_predicates_are_measure_only_strict_and_never_complete_terms():
    spec = governance.analysis(governance.configuration(sample.governance()))
    fields = sample.equipment()["data"]["field_types"]
    # ES keeps its native mapping checks: only untransformed keyword doc
    # values may provide the exact string to the same matcher.
    from terminator.analysis.portable.elasticsearch import _check_mapping
    bound = bind(spec, {"data_profile": {"field_types": fields}})
    mapping = {name: {"type": "keyword"} for name in bound.fields}
    _check_mapping(mapping, bound)
    with pytest.raises(ValueError, match="映射不支持"):
        _check_mapping({**mapping, "note": {"type": "text"}}, bound)
    with pytest.raises(ValueError, match="额外转换"):
        _check_mapping({**mapping, "note": {"type": "keyword", "normalizer": "case_fold"}}, bound)
    pred = next(m.where[0] for m in spec.measures if m.key == "covered_0")
    matched = _matcher(bound, [pred])
    assert matched({"note": "例行校准"}) and not matched({"note": None}) and not matched({"note": "校 准"})
    negated = next(m.where for m in spec.measures if m.key == "assigned_1")
    assert any(p.op == "not_contains" for p in negated)
    exclusive = _matcher(bound, negated)
    assert exclusive({"note": "换件", "tag":"待复查"})
    assert not exclusive({"note": None, "tag":"待复查"})
    with pytest.raises(ValueError, match="授权筛选"):
        bind(spec, {"data_profile": {"field_types": fields, "row_filters": [pred.model_dump()]}})
    with pytest.raises(ValueError, match="取数范围"):
        AnalysisSpec(measures=spec.measures, filters=[pred])
    with pytest.raises(ValueError, match="精确文本"):
        spec.check_fields({**fields, "note": "integer"})
    with pytest.raises(ValueError, match="当前数据集"):
        spec.check_fields({k: v for k, v in fields.items() if k != "note"})
    with pytest.raises(ValueError, match="普通文本字符"):
        bad = deepcopy(sample.governance())
        bad["governance_actions"][0]["condition"]["value"] = ""
        governance.configuration(bad)
    assert not composition_fields(describe("terms_distribution", {"size": 10_000}), "items")
    assert not composition_fields(describe("aggregate", {"limit": 100, **{
        "dimensions": [{"key": "site"}], "measures": [{"key": "n"}],
    }}), "items")
