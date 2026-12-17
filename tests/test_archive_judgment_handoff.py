from types import SimpleNamespace

from terminator.api.report_reading import HandoffRequest, profile_plan


def test_fixed_judgment_preserves_source_and_excludes_rejected_candidate_and_live_sections():
    fields = {"order": "订单号", "status": "取消", "complaint": "投诉", "cancelled": "已取消", "flagged": "是"}
    block = {"position": "第 4 段", "level": 0, "kind": "段落", "text": "负责人原话。", "note": "", "image": "", "rows": []}
    req = HandoffRequest(revision=1, title="续做六月", month="2026-06", date_field="日期", keep_static=True)
    retain = SimpleNamespace(month="2026-06", action="retain", note="依现场笔记保留")
    reject = SimpleNamespace(month="2026-06", action="reject", note="没有证明因果", candidate="不应出现在成品的建议")
    source = {"author": "human"}
    for decision, name in [(retain, "保留原话"), (reject, "拒绝建议")]:
        plan = profile_plan(req, fields, [block], [0], "report", source_month="2026-05", judgments={0:(decision,source)})
        out = " ".join(b["text"] for b in plan["sections"]["judgment_archive"]["blocks"])
        assert all(x in out for x in (name,"2026-05","2026-06","负责人原话","原报告人工判断",decision.note))
        assert "不应出现在成品的建议" not in out
        assert "不是本次计算结果" in out
        assert "人工决定" not in str(plan["sections"]["live_stats"])
        assert "历史静态资料 · 2026-05" in str(plan["sections"]["source_intro"])
    assert "judgment_archive" not in profile_plan(req,fields,[block],[0],"report")["sections"]


def test_handoff_only_offers_current_judgments_with_confirmed_original(tmp_path):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from terminator.api.report_reading import review_router
    from terminator.report_history import write_manifest

    out = tmp_path / "outputs"
    folder = out / "report_may"
    original = folder / "markdown" / "may.md"
    original.parent.mkdir(parents=True)
    original.write_text("# 五月\n\n负责人原话。")
    write_manifest(folder, profile="cafe", outputs={"report": original}, extra={"report_month":"2026-05","mock":False})
    app = FastAPI()
    app.include_router(review_router(tmp_path / "state", outputs_root=out))
    c = TestClient(app)
    draft = c.post("/api/report-reviews/from-archive/report_may").json()
    uri = "/api/report-reviews/" + draft["id"]
    rev = c.put(uri + "/advice/1", json={"action":"retain","author":"human","month":"2026-05","revision":0}).json()["revision"]
    body = {"order":"订单号","status":"取消状态","complaint":"投诉标记","cancelled":"取消","flagged":"是"}

    def doc(flag):
        rr = c.post(uri + "/materials", data={"month":"2026-06"},
                    files={"material":("june.csv","订单号,取消状态,投诉标记,订单日期\n1,有效,"+flag+",2026-06-15")})
        assert rr.is_success
        return rr.json()

    def trial(version):
        r = c.post(uri + "/trial", json={**body,"revision":version}).json()
        rr = c.put(uri + "/trial", json={"model":"orders","revision":r["revision"]})
        assert rr.is_success
        return rr.json()["revision"]

    material = doc("是")
    rev = trial(material["revision"])
    rr = c.put(uri + "/advice/1/judgment", json={"action":"retain","note":"留痕","revision":rev})
    assert rr.is_success
    assert c.get(uri + "/handoff").json()["judgment_count"] == 0
    change = c.put(uri + "/decisions/1", json={"status":"confirmed","revision":rr.json()["revision"]})
    assert change.is_success
    assert c.get(uri + "/handoff").json()["judgment_count"] == 1
    edit = {"action":"revise","candidate":"投诉率 3.15%，需复查。","note":"录入复查备注",
            "revision":change.json()["revision"]}
    assert c.put(uri + "/advice/1/judgment", json=edit).status_code == 422
    report = c.put(uri + "/advice/1/judgment", json={**edit,"acknowledge_rate_conflict":True}).json()
    assert report["judgments"]["1"]["rate_conflict"] and report["undo_source"] == 1
    assert report["judgments"]["1"]["current_rate"] == "100.00"
    assert c.put(uri + "/advice/1/judgment", json=edit).status_code == 409
    def replay(direction, before, expected):
        after = c.post(uri + "/advice/judgment-history",
                       json={"action":direction,"source":1,"revision":before["revision"]})
        assert after.is_success, after.text
        assert after.json()["judgments"]["1"]["action"] == expected
        return after.json()

    undo = replay("undo", report, "retain")
    assert not undo["judgments"]["1"]["rate_conflict"]
    assert undo["redo_source"] == 1
    redo = replay("redo", undo, "revise")
    assert redo["judgments"]["1"]["rate_conflict"] and redo["judgments"]["1"]["candidate"] == edit["candidate"]
    undo = replay("undo", redo, "retain")
    rr = c.put(uri + "/advice/1/judgment",
               json={**edit,"action":"adopt","candidate":"先看原始记录再作判断。","revision":undo["revision"]})
    assert rr.is_success and rr.json()["redo_source"] is None
    assert c.delete(uri + "/materials/" + material["evidence"][0]["id"]).is_success
    next_version = doc("否")
    trial(next_version["revision"])
    assert c.get(uri + "/handoff").json()["ready"]
    assert c.get(uri + "/handoff").json()["judgment_count"] == 0

    invalid = c.get(uri + "/advice").json()
    assert invalid["judgments"]["1"]["stale"] and invalid["undo_source"] is None
    assert c.post(uri + "/advice/judgment-history",
                  json={"action":"undo","source":1,"revision":invalid["revision"]}).status_code == 409
