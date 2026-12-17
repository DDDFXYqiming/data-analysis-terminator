import hashlib
import io
import sqlite3

import pytest
from docx import Document
from fastapi import FastAPI
from fastapi.testclient import TestClient

from terminator.api.report_reading import review_router
from terminator.report_reading import read_report


def test_markdown_structure_and_original_lines():
    blocks = read_report(
        "report.md",
        rb"""# June
## Sales
### Stores
|Store|Orders|
|---|---|
|A\|B|12|

- list

> quoted

~~~
# example
~~~

![chart](missing.png)
""",
    )
    assert [b["level"] for b in blocks if b["level"]] == [1, 2, 3]
    assert blocks[3]["rows"][-1] == ["A|B", "12"]
    assert [b["kind"] for b in blocks[4:7]] == ["列表", "引用", "代码示例"]
    assert blocks[-1]["note"] and blocks[-1]["position"] == "行 16–16"
    assert read_report("bad.md", b"|a|b|\n|--|--|\n|1|2|3|")[0]["note"]


def test_static_html_skips_active_content():
    blocks = read_report(
        "report.html",
        b"""<h1>June</h1>
    <p>before<script>changeTitle()</script> after</p>
    <form>private</form><img src="https://example.invalid/chart.png">
    <table><tr><td>A</td><td>3</td></tr></table><canvas></canvas>""",
    )
    assert blocks[0]["level"] == 1
    assert "changeTitle" not in str(blocks) and "private" not in str(blocks)
    assert "example.invalid" not in str(blocks)
    assert sum(bool(b["note"]) for b in blocks) == 4
    assert any(b["rows"] == [["A", "3"]] for b in blocks)


def test_docx_body_order_and_separate_header():
    doc = Document()
    doc.sections[0].header.paragraphs[0].text = "header"
    doc.add_heading("June", 1)
    table = doc.add_table(rows=1, cols=2)
    table.cell(0, 0).merge(table.cell(0, 1)).text = "combined"
    doc.add_paragraph("chart", style="Caption")
    stream = io.BytesIO()
    doc.save(stream)
    blocks = read_report("report.docx", stream.getvalue())
    assert [b["kind"] for b in blocks] == ["1 级标题", "表格", "图题", "页眉页脚"]
    assert blocks[1]["note"] and blocks[1]["rows"] == [["combined"]]


@pytest.fixture
def api(tmp_path):
    app = FastAPI()
    app.include_router(review_router(tmp_path))
    return TestClient(app)


def test_review_independent_immutable_sources_and_confirmation(api, tmp_path):
    path = "/api/report-reviews"
    for data in (b"# June\n\n![img](missing)", b"# July"):
        result = api.post(path, files={"report": ("same.md", data)})
        assert result.status_code == 200
    latest, first = api.get(path).json()
    assert latest["digest"] != first["digest"]
    key = path + "/" + first["id"]
    assert api.put(key + "/confirmed", json=[1], headers={"If-Match": "0"}).status_code == 422
    assert api.put(key + "/confirmed", json=[0], headers={"If-Match": "0"}).status_code == 200
    assert api.get(key).json()["confirmed"] == [0]
    assert api.get(path + "/" + latest["id"]).json()["confirmed"] == []
    assert api.post(key + "/materials", files={"material": ("June.csv", b"x\n3")}).status_code == 200
    assert len(api.get(key).json()["materials"]) == 1
    assert not api.get(path + "/" + latest["id"]).json()["materials"]
    assert api.put(key + "/confirmed", json=[], headers={"If-Match": "2"}).json()["confirmed"] == []
    with sqlite3.connect(tmp_path / "reviews.sqlite3") as db:
        assert (
            db.execute("SELECT original FROM reviews WHERE id=?", (first["id"],)).fetchone()[0]
            == b"# June\n\n![img](missing)"
        )


@pytest.mark.parametrize(
    ("name", "data"),
    [("empty.md", b""), ("bad.docx", b"bad"), ("binary.md", b"\x00"), ("unknown.pdf", b"hello")],
)
def test_rejected_source_does_not_create_draft(api, name, data):
    assert api.post("/api/report-reviews", files={"report": (name, data)}).status_code == 422
    assert api.get("/api/report-reviews").json() == []


def test_periods_are_isolated_and_moves_retain_originals(api, tmp_path):
    path = "/api/report-reviews"
    june = b"# 2026-06 Orders"
    may = b"# 2026-05 Orders"
    june_id = api.post(path, files={"report": ("June.md", june)}).json()["id"]
    may_id = api.post(path, files={"report": ("May.md", may)}).json()["id"]
    path += "/" + june_id
    for month, key in (("2026-05", may_id), ("2026-06", june_id)):
        assert api.put(path + "/periods", json={"month": month, "key": key}).status_code == 200
    result = api.get(path).json()
    assert result["suggested_months"] == ["2026-06"]
    assert result["periods"]["2026-05"]["suggested_months"] == ["2026-05"]
    raw = b"order_date,amount\n2026-06-15,9\n"

    def add(name, body):
        return api.post(path + "/materials", files={"material": (name, body)}, data={"month": "2026-05"})

    added = add("Wrong.csv", raw).json()["evidence"][0]
    assert added["month"] == "2026-05" and added["tables"][0]["months"] == ["2026-06"]
    assert add("Duplicate.csv", raw).status_code == 409
    assert add("Broken.xlsx", b"bad").status_code == 422
    endpoint = path + "/materials/" + added["id"]
    assert api.put(endpoint, data={"month": "2026-06"}).json()["evidence"][0]["month"] == "2026-06"
    assert api.delete(endpoint).json()["evidence"] == []
    with sqlite3.connect(tmp_path / "reviews.sqlite3") as db:
        assert db.execute("SELECT original FROM reviews WHERE id=?", (june_id,)).fetchone()[0] == june
        assert db.execute("SELECT original FROM reviews WHERE id=?", (may_id,)).fetchone()[0] == may


def test_period_archive_reads_each_partition_and_detects_ambiguous_rows():
    import zipfile

    from terminator.report_materials import inspect_material

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("first.csv", "order_date,n\n2026-05-15,1\n")
        z.writestr("second.csv", "order_date,n\n2026-06-15,2\n,3\n")
    a, b = inspect_material("June.zip", buf.getvalue())
    assert (a.rows, a.months, a.undated) == (1, ["2026-05"], 0)
    assert (b.rows, b.months, b.undated) == (2, ["2026-06"], 1)
    assert a.signature != b.signature


def test_decision_revision_scope_and_unrelated_note(api):
    raw = b"# 2026-06 ratios\n## rankings\n## note"
    base = "/api/report-reviews"
    key = api.post(base, files={"report": ("June.md", raw)}).json()["id"]
    url = base + "/" + key
    month = {"month": "2026-06", "key": key}
    api.put(url + "/periods", json=month)

    def save(i, status, v, scope="", text=""):
        return api.put(
            f"{url}/decisions/{i}", json={"status": status, "revision": v, "month": scope, "note": text}
        )

    assert save(0, "confirmed", 1, "2026-06", "ratio").status_code == 200
    assert save(1, "skipped", 2).status_code == 200
    assert save(2, "confirmed", 3, text="business note").json()["confirmed"] == [0, 2]
    assert save(0, "pending", 2).status_code == 409
    after = api.put(url + "/periods", json={**month, "scope": "valid orders only"}).json()
    assert after["confirmed"] == [2]
    assert after["decisions"]["0"]["stale"]
    assert after["decisions"]["1"]["status"] == "skipped"
    assert after["decisions"]["2"]["note"] == "business note"
    assert (
        api.put(url + "/confirmed", json=[0], headers={"If-Match": str(after["revision"])}).status_code == 409
    )
    assert save(2, "pending", after["revision"], text="retain after undo").json()["confirmed"] == []
    assert api.get(url).json()["decisions"]["2"]["note"] == "retain after undo"


def test_fragment_decisions_do_not_replace_other_equal_literals(api, tmp_path):
    raw = "6 月有效订单共 10,000 单，涉及投诉 231 单，投诉率 2.31%。\n\n门店 001、试行 30 天；批次 231。".encode()
    draft = api.post("/api/report-reviews", files={"report": ("June.md", raw)}).json()
    url = f"/api/report-reviews/{draft['id']}/fragments"
    found = api.get(url).json()["candidates"]
    assert [(f["original"], f["kind"]) for f in found] == [
        ("6 月", "period"),
        ("10,000", "metric"),
        ("231", "metric"),
        ("2.31%", "metric"),
        ("001", "fixed"),
        ("30", "fixed"),
        ("231", "unknown"),
    ]
    assert found[2]["id"] != found[-1]["id"]
    edits = {f["id"]: {"kind": f["kind"], "confirmed": True} for f in found[:4]}
    values = {f["id"]: new for f, new in zip(found[1:4], ["12000", "240", "2"], strict=True)}
    body = {"revision": 0, "next_month": "2026-07", "decisions": edits, "values": values}
    bad = {**body, "values": {**values, found[-1]["id"]: "9"}}
    assert api.put(url, json=bad).status_code == 422
    result = api.put(url, json=body).json()
    assert result["preview"] == {"0": "7 月有效订单共 12,000 单，涉及投诉 240 单，投诉率 2.00%。"}
    assert api.put(url, json=body).status_code == 409
    assert api.get(url).json() == result
    with sqlite3.connect(tmp_path / "reviews.sqlite3") as db:
        assert db.execute("SELECT original FROM reviews WHERE id=?", (draft["id"],)).fetchone()[0] == raw


def test_advice_is_separate_from_immutable_report_and_rules(api, tmp_path):
    raw = "## 经营建议\n\n海岸店开业未满一个月。\n\n持续跟踪服务反馈。".encode()
    path = "/api/report-reviews"
    draft = api.post(path, files={"report": ("2026-06.md", raw)}).json()
    url = f"{path}/{draft['id']}/advice"
    first = {
        "revision": 0,
        "action": "retain",
        "author": "human",
        "month": "2026-06",
        "evidence": 2,
        "review_month": "2026-07",
        "review_evidence": "本期海岸店营业 49 天",
    }
    assert api.put(url + "/1", json={**first, "review_month": "2026-06"}).status_code == 422
    result = api.put(url + "/1", json=first).json()
    assert result["records"]["1"]["review_evidence"] == "本期海岸店营业 49 天"
    assert (
        api.put(
            url + "/2", json={**first, "action": "requirement", "requirement": "持续跟踪服务反馈"}
        ).status_code
        == 409
    )
    second = {"revision": 1, "action": "requirement", "month": "2026-06", "requirement": "持续跟踪服务反馈"}
    assert api.put(url + "/2", json=second).json()["records"]["2"]["action"] == "requirement"
    assert api.get(f"{path}/{draft['id']}").json()["confirmed"] == []
    with sqlite3.connect(tmp_path / "reviews.sqlite3") as db:
        assert db.execute("SELECT original FROM reviews WHERE id=?", (draft["id"],)).fetchone()[0] == raw


def test_historical_trial_uses_actual_rows_and_reports_missing_fields(api):
    endpoint = "/api/report-reviews"
    raw = "# 2026-06\n\n投诉率 50.00%".encode()
    key = api.post(endpoint, files={"report": ("June.md", raw)}).json()["id"]
    url = f"{endpoint}/{key}"
    assert api.put(url + "/periods", json={"month": "2026-06", "key": key}).status_code == 200
    data = b"order_id,order_date,status,complaint\n1,2026-06-01,ok,yes\n1,2026-06-01,ok,yes\n2,2026-06-01,ok,no\n3,2026-06-01,cancelled,no\n"
    assert (
        api.post(
            url + "/materials", files={"material": ("June.csv", data)}, data={"month": "2026-06"}
        ).status_code
        == 200
    )
    boot = api.get(url + "/trial").json()
    fields = {
        "revision": boot["revision"],
        "order": "order_id",
        "status": "status",
        "complaint": "complaint",
        "cancelled": "cancelled",
        "flagged": "yes",
    }
    wrong = api.post(url + "/trial", json={**fields, "order": "absent"}).json()
    assert wrong["periods"][0]["issues"] and wrong["periods"][0]["orders"] is None
    assert api.put(url + "/trial", json={"revision": wrong["revision"], "model": "orders"}).status_code == 422
    correct = api.post(url + "/trial", json={**fields, "revision": wrong["revision"]}).json()
    p = correct["periods"][0]
    assert p["duplicate_valid_rows"] == 1 and p["cancelled_rows"] == 1
    assert p["orders"]["rate"] == "50.00" and p["orders"]["matches_source"] is True
    assert p["rows"]["rate"] == "66.67" and p["rows"]["matches_source"] is False
    assert correct["decision"] == "pending"
    assert (
        api.put(url + "/trial", json={"revision": correct["revision"], "model": "orders"}).json()["decision"]
        == "orders"
    )
    api.put(url + "/periods", json={"month": "2026-06", "key": key, "scope": "some narrower scope"})
    after = api.get(url + "/trial").json()
    assert after["stale"]
    assert api.put(url + "/trial", json={"revision": after["revision"], "model": "rows"}).status_code == 409


def test_store_review_protects_original_order_and_recomputes_explicit_fields(api):
    source = (
        "# 2026-06\n\n|门店|有效订单|营业天数|\n|---|---|---|\n|青岚|2|35|"
        "\n|海岸|1|18|\n|合计|3||\n\n表注：保留营业不足 30 天的门店。"
    ).encode()
    root = "/api/report-reviews"
    draft = api.post(root, files={"report": ("June.md", source)}).json()
    url = f"{root}/{draft['id']}"
    raw = (
        "门店,订单号,营业天数,状态,日期\n海岸,A,49,有效,2026-07-01\n海岸,A,49,有效,2026-07-01"
        "\n海岸,B,49,有效,2026-07-02\n青岚,C,61,有效,2026-07-02\n青岚,D,61,取消,2026-07-03"
    ).encode()
    assert (
        api.post(
            url + "/materials", files={"material": ("July.csv", raw)}, data={"month": "2026-07"}
        ).status_code
        == 200
    )
    init = api.get(url + "/stores").json()
    cols = init["sources"][0]["suggested"]
    request = {
        "revision": init["revision"],
        "original": init["sources"][0]["index"],
        "original_columns": cols,
        "original_month": "2026-06",
        "month": "2026-07",
        "mapping": {
            "store": "门店",
            "order": "订单号",
            "days": "营业天数",
            "status": "状态",
            "cancelled": "取消",
        },
    }
    run = api.post(url + "/stores", json=request).json()
    o = run["outcome"]
    assert [r["name"] for r in o["original"]["rows"]] == ["青岚", "海岸"]
    assert o["original"]["orders"] == 3 and o["original"]["totals"] == [["合计", "3", ""]]
    assert "不足 30 天" in o["original"]["footnotes"][0]
    assert o["computed"] == [
        {"name": "海岸", "orders": 2, "days": 49},
        {"name": "青岚", "orders": 1, "days": 61},
    ]
    assert run["adopted"] == "pending"
    assert (
        api.put(url + "/stores", json={"revision": run["revision"], "choice": "computed"}).json()["adopted"]
        == "computed"
    )
    assert api.post(url + "/stores", json=request).status_code == 409


def test_trend_table_never_invents_missing_month_or_extrapolates(api):
    content = (
        "## 2026-06 趋势\n\n| 月份 | 投诉率 |\n| --- | --- |\n| 2026-06 | 2.31% |\n| 2026-04 | 2.85% |\n"
    ).encode()
    path = "/api/report-reviews"
    key = api.post(path, files={"report": ("trend.md", content)}).json()["id"]
    path += f"/{key}/trend"
    schema = api.get(path).json()
    row = schema["sources"][0]
    config = {
        "revision": schema["revision"],
        "mode": "table",
        "original_month": "2026-06",
        "table": row["index"],
        "unit": "%",
        "month_col": 0,
        "value_col": 1,
    }
    assert api.post(path, json={**config, "unit": "元"}).status_code == 422
    result = api.post(path, json=config).json()
    assert [(p["month"], p["value"]) for p in result["points"]] == [
        ("2026-04", "2.85"),
        ("2026-05", None),
        ("2026-06", "2.31"),
    ]
    assert result["decision"] == "pending"
    assert (
        api.put(path, json={"revision": result["revision"], "choice": "series"}).json()["decision"]
        == "series"
    )


def test_profile_handoff_is_idempotent_and_separates_static_from_live(tmp_path):
    from terminator.api.app import ProfileCreateRequest, _new_profile_parts
    from terminator.config.profile import read_profile
    from terminator.data import dataset

    profile_root = tmp_path / "profiles"
    app = FastAPI()
    app.include_router(
        review_router(
            tmp_path / "drafts",
            profile_root,
            lambda plan, name: _new_profile_parts(ProfileCreateRequest.model_validate(plan), name),
        )
    )
    with TestClient(app) as local_api:
        path = "/api/report-reviews"
        raw = "# 2026-06\n\n投诉率 50.00%\n\n保留经营原话".encode()
        key = local_api.post(path, files={"report": ("June.md", raw)}).json()["id"]
        base = f"{path}/{key}"
        assert local_api.put(base + "/periods", json={"month": "2026-06", "key": key}).is_success
        data = b"order_id,order_date,status,complaint\n1,2026-06-01,ok,yes\n2,2026-06-01,ok,no\n"
        assert local_api.post(
            base + "/materials", files={"material": ("x.csv", data)}, data={"month": "2026-06"}
        ).is_success
        fields = {
            "revision": 2,
            "order": "order_id",
            "status": "status",
            "complaint": "complaint",
            "cancelled": "cancelled",
            "flagged": "yes",
        }
        assert local_api.post(base + "/trial", json=fields).is_success
        assert local_api.put(base + "/trial", json={"revision": 3, "model": "orders"}).is_success
        assert local_api.put(base + "/decisions/2", json={"revision": 4, "status": "confirmed"}).is_success
        args = {
            "revision": 5,
            "title": "History",
            "date_field": "order_date",
            "month": "2026-06",
            "keep_static": False,
        }
        assert local_api.post(base + "/handoff", json=args).status_code == 422 and not profile_root.exists()
        result = local_api.post(base + "/handoff", json={**args, "keep_static": True}).json()
        target = profile_root / result["profile"]
        profile = read_profile(str(target))
        assert dataset.versions(target, profile["data"])[0].rows == 2
        assert profile["metrics"]["metrics"][0]["module"] == "object_conversion"
        assert profile["report"]["outputs"]["docx"]
        retry = local_api.post(base + "/handoff", json={**args, "keep_static": True}).json()
        assert (
            retry["profile"] == result["profile"]
            and retry["reused"]
            and len(list(profile_root.iterdir())) == 1
        )
        assert local_api.get(base).json()["blocks"][2]["text"] == "保留经营原话"


def test_bound_sentence_uses_exact_fragments_and_keeps_other_values_static():
    from terminator.report_fragments import candidates
    from terminator.report_profile_handoff import HandoffRequest, profile_plan

    report = "6 月有效订单共 10,000 单，涉及投诉 231 单，投诉率 2.31%；门店 001、试行 30 天，另记 231。"
    blocks = read_report("june.md", report.encode())
    fs = candidates(blocks)
    decision = {f.id: {"confirmed": True, "kind": f.kind} for f in fs}
    config = dict(revision=0, title="Bound", month="2026-06", date_field="日期")
    mapping = {f.id: k for f, k in zip(fs[:4], ("period", "valid", "complaints", "rate"), strict=True)}
    fields = {"order": "订单号", "status": "状态", "complaint": "投诉", "cancelled": "取消", "flagged": "是"}
    args = HandoffRequest(**config, bindings=mapping)
    plan = profile_plan(args, fields, blocks, [0], "history_case", decision)
    last = plan["sections"]["live_stats"]["blocks"][-1]
    assert last["metric"] == "history_order_conversion"
    assert (
        last["text"]
        == "{monthLabelSpaced}有效订单共 {baseObjects} 单，涉及投诉 {convertedObjects} 单，投诉率 {rate:pct}；门店 001、试行 30 天，另记 231〔历史值，未绑定〕。"
    )
    fixed = HandoffRequest(**config, bindings={fs[4].id: "valid"})
    with pytest.raises(ValueError, match="片段未确认"):
        profile_plan(fixed, fields, blocks, [0], "history_case", decision)
    with pytest.raises(ValueError, match="片段未确认"):
        profile_plan(args, fields, blocks, [], "history_case", decision)


def test_formal_handoff_view_plan_uses_registered_metrics():
    from terminator.api.app import ProfileCreateRequest, _new_profile_parts
    from terminator.report_profile_handoff import HandoffRequest, profile_plan
    from terminator.report_reading import read_report

    fields = {"order": "订单号", "status": "状态", "complaint": "投诉", "cancelled": "取消", "flagged": "是"}
    mapping = {"store": "门店", "days": "营业天数", "order": "订单号", "status": "状态", "cancelled": "取消"}
    req = HandoffRequest(
        revision=0,
        title="Views",
        month="2026-06",
        date_field="订单日期",
        include_trend=True,
        include_stores=True,
    )
    plan = profile_plan(req, fields, read_report("june.md", b"# June"), [0], "history_views", stores=mapping)
    parts = _new_profile_parts(ProfileCreateRequest.model_validate(plan), "history_views")
    assert parts["data"]["field_aliases"]["营业天数"] == "operating_days"
    by_days = profile_plan(
        req,
        fields,
        read_report("june.md", b"# June"),
        [0],
        "history_views",
        stores={**mapping, "sort": "days"},
    )
    ranking = next(item for item in by_days["metrics"] if item["id"] == "history_store_ranking")
    assert ranking["sort"][0] == {"key": "days_max", "order": "desc"}
    assert parts["metrics"]["metrics"][0]["conversion_month_field"] == "order_date"
    blocks = parts["render"]["content_templates"]["sections"]["live_trend"]["blocks"]
    assert blocks[0]["rows"] == "groupRows"
    assert blocks[0]["chart_type"] == "line"
    assert blocks[0]["metric"] == parts["metrics"]["metrics"][0]["id"]


def test_historical_handoff_uses_confirmed_columns_and_date_availability_from_selected_month(tmp_path):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from terminator.api.app import ProfileCreateRequest, _new_profile_parts
    from terminator.config.profile import read_profile

    profiles = tmp_path / "profiles"
    app = FastAPI()
    app.include_router(review_router(
        tmp_path / "drafts", profiles,
        lambda plan, name: _new_profile_parts(ProfileCreateRequest.model_validate(plan), name),
    ))
    with TestClient(app) as c:
        root = "/api/report-reviews"
        may_raw = "# 2026-05\n\n投诉率 50%。".encode()
        june_raw = "# 2026-06\n\n投诉率 0%。".encode()
        may = c.post(root, files={"report":("May.md",may_raw)}).json()["id"]
        june = c.post(root, files={"report":("June.md",june_raw)}).json()["id"]
        url = root + "/" + june
        for month,key in (("2026-05",may),("2026-06",june)):
            assert c.put(url+"/periods",json={"key":key,"month":month}).is_success

        def material(month,name,raw):
            response=c.post(url+"/materials",data={"month":month},files={"material":(name,raw.encode())})
            assert response.is_success,response.text
            return response.json()

        material("2026-05","may.csv","order_no,order_date,status,complaint\n1,2026-05-01,有效,是\n2,2026-05-01,有效,否\n")
        doc=material("2026-06","june.csv","订单号,订单编号,订单日期,取消状态,投诉标记\nx,1,2026-06-01,有效,否\nx,2,2026-06-01,有效,否\n")
        specs=c.get(url+"/trial").json()
        assert specs["period_candidates"]["2026-06"]["order"]==["订单号","订单编号"]
        assert specs["period_candidates"]["2026-05"]["order"]==["order_no"]
        current={"order":"订单编号","status":"取消状态","complaint":"投诉标记"}
        fields={"order":"order_no","status":"status","complaint":"complaint","cancelled":"取消","flagged":"是"}
        result=c.post(url+"/trial",json={**fields,"revision":doc["revision"],"period_columns":{"2026-06":current}})
        assert result.is_success,result.text
        data=result.json()
        assert data["period_columns"]=={"2026-06":current}
        assert [(p["month"],p["orders"]["denominator"],p["orders"]["numerator"]) for p in data["periods"]]==[
            ("2026-05",2,1),("2026-06",2,0),
        ]
        assert data["reused_periods"]==[]
        changed=c.post(url+"/trial", json={**fields,"revision":data["revision"],
                       "period_columns":{"2026-06":{**current,"order":"订单号"}}}).json()
        assert changed["reused_periods"]==["2026-05"]
        assert changed["periods"][0]["orders"]==data["periods"][0]["orders"]
        assert changed["periods"][1]["orders"]["denominator"]==1
        # A change to a shared filter affects every period, even with the same files.
        broad=c.post(url+"/trial", json={**fields,"revision":changed["revision"],"flagged":"否",
                       "period_columns":{"2026-06":current}}).json()
        assert broad["reused_periods"]==[]
        assert broad["periods"][1]["orders"]["numerator"]==2
        data=c.post(url+"/trial",json={**fields,"revision":broad["revision"],"period_columns":{"2026-06":current}}).json()
        confirmed=c.put(url+"/trial",json={"revision":data["revision"],"model":"orders"})
        assert confirmed.is_success
        proposal=c.get(url+"/handoff").json()
        assert proposal["date_fields_by_period"]=={"2026-06":["订单日期"]}
        assert proposal["fields_by_period"]["2026-06"]["order"]=="订单编号"
        assert [step["module"] for step in proposal["module_steps"]]==["object_conversion","metric_formula"]
        args={"revision":proposal["revision"],"title":"字段期间验收","month":"2026-06"}
        assert c.post(url+"/handoff",json={**args,"date_field":"order_date"}).status_code==422
        res=c.post(url+"/handoff",json={**args,"date_field":"订单日期"})
        assert res.is_success,res.text
        result=read_profile(str(profiles/res.json()["profile"]))
        assert result["data"]["field_aliases"]["订单编号"]=="order_id"
        assert [metric["module"] for metric in result["metrics"]["metrics"]]==[
            item["module"] for item in proposal["module_steps"]
        ]
        assert c.get(url).json()["digest"]==hashlib.sha256(june_raw).hexdigest()
