from fastapi import FastAPI
from fastapi.testclient import TestClient
import pytest

from terminator.api.report_reading import review_router
from terminator.report_history import write_manifest
from terminator.report_period_facts import read_fact_attachment, period_values, fact_lines


def test_uses_only_placed_original_facts_and_does_not_flatten_missing_or_conflict():
    blocks=[
        {"position":"行 3","text":"首次响应时限：30 分钟，回访满意度：96%。"},
        {"position":"行 7","text":"2026-04 首次响应时限：60 分钟。"},
        {"position":"行 9","text":"续做时的两期口径记录","level":2},
        {"position":"行 10","text":"首次响应时限：90 分钟。"},
    ]
    old=period_values(blocks,None,"2026-05")
    assert old.response.value=="30" and old.response.source=="原件记录 · 行 3"
    assert old.callback.value=="96" and old.callback.kind=="archive"
    newer=period_values([],{"name":"六月小表","values":{"response":"15"}},"2026-06")
    assert newer.response.kind=="attachment" and newer.callback.status=="missing"
    assert "2026-06 回访满意度：缺少回访依据，无法核实。" in fact_lines({"2026-06":newer})
    disputed=period_values(blocks,{"name":"补充","values":{"response":"20"}},"2026-05")
    assert disputed.response.status=="conflict" and disputed.response.value==""
    assert read_fact_attachment("六月.csv","月份,首次响应时限（分钟）,回访满意度（%）\n2026-06,15,0\n".encode(),"2026-06")=={
        "response":"15","callback":"0",
    }
    with pytest.raises(ValueError,match="月份"):
        read_fact_attachment("七月.csv","月份,首次响应时限（分钟）\n2026-07,15\n".encode(),"2026-06")
    with pytest.raises(ValueError,match="一行"):
        read_fact_attachment("多行.csv","月份,首次响应时限（分钟）\n2026-06,15\n2026-06,20\n".encode(),"2026-06")


def test_replacing_period_context_requires_confirmation_but_does_not_rescan_orders(tmp_path):
    outputs=tmp_path/"outputs"
    directory=outputs/"report_may"
    old=directory/"markdown/may.md"
    old.parent.mkdir(parents=True)
    original="# 2026-05\n\n投诉率 50.00%，首次响应时限 30 分钟，回访满意度 96%。\n".encode()
    old.write_bytes(original)
    write_manifest(directory,profile="fixture",generated_at=1780272000,outputs={"report":old},
                   extra={"report_month":"202605","mock":False})
    app=FastAPI()
    app.include_router(review_router(tmp_path/"reviews",outputs_root=outputs))
    c=TestClient(app)
    root="/api/report-reviews/from-archive/report_may"
    res=c.post(root)
    assert res.status_code==200,res.text
    path="/api/report-reviews/"+res.json()["id"]
    for month in ("05","06"):
        rows=f"订单号,订单日期,取消状态,投诉标记\n{month}1,2026-{month}-01,有效,是\n{month}2,2026-{month}-02,有效,否".encode()
        result=c.post(path+"/materials",files={"material":(f"{month}.csv",rows)},data={"month":"2026-"+month})
        assert result.status_code==200,result.text
    rev=c.get(path+"/trial").json()["revision"]
    data={"order":"订单号","status":"取消状态","complaint":"投诉标记","cancelled":"取消","flagged":"是","revision":rev}
    first=c.post(path+"/trial",json=data).json()
    initial=c.put(path+"/trial",json={"revision":first["revision"],"model":"orders"}).json()
    assert initial["decision"]=="orders"
    material="月份,首次响应时限（分钟）,回访满意度（%）\n2026-06,15,\n".encode()
    route=path+"/period-facts/2026-06"
    uploaded=c.put(route,files={"material":("六月口径.csv",material)},data={"revision":initial["revision"]})
    assert uploaded.status_code==200,uploaded.text
    facts=uploaded.json()["period_facts"]
    assert facts["2026-05"]["callback"]["value"]=="96"
    assert facts["2026-06"]["response"]["value"]=="15" and facts["2026-06"]["callback"]["status"]=="missing"
    stale=c.get(path+"/trial").json()
    assert stale["stale"] and c.put(path+"/trial",json={"revision":stale["revision"],"model":"orders"}).status_code==409
    refreshed=c.post(path+"/trial",json={**data,"revision":stale["revision"]}).json()
    assert not refreshed["stale"] and refreshed["decision"]=="pending"
    assert refreshed["reused_periods"]==["2026-05","2026-06"]
    assert c.get(path+"/handoff").json()["ready"] is False
    assert old.read_bytes()==original
