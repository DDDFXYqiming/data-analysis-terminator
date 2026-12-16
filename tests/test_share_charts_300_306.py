from types import SimpleNamespace

from terminator.render.chart_docx import render_metric_chart
from terminator.render.share_charts import donut_shares, stack_shares
from terminator.render.table_section import render_table_section


def test_stack_denominator_and_bad_rows():
    rows = [dict(k=k,g=g,n=n) for k,g,n in
            [("甲","A",30),("甲","B",70),("乙","A",3),("乙","B",7),
             ("丙","A",0),("丙","B",0),("丁","A",-1),("丁","B",2)]]
    _, items, partial = stack_shares({"truncated":True}, rows, "k", "g", "n", 0)
    assert partial
    assert stack_shares({"buckets":[{"g":{"sum_other_doc_count":4}}]}, rows, "k", "g", "n", 0)[2]
    assert [x[2] for x in items] == [100,10,0,2]
    assert items[2][3] == "无基数" and "不适用" in items[3][3]
    assert [x[1]["A"]/x[2] for x in items[:2]] == [.3,.3]


def test_ring_denominator_before_limit_and_known_share_without_total():
    rows = [dict(k="茶",v=60),dict(k="糕",v=25),dict(k="其余",v=15)]
    full = donut_shares({},rows,"k","v",2,False,True,"")
    assert full["center"] == 100
    assert [(name,pct) for name,_,pct,_ in full["items"]] == [("茶",60),("糕",25),("其余（未展示）",15)]
    partial = donut_shares({"complete":False},rows,"k","v",2,False,True,"")
    assert partial["center"] is None
    assert donut_shares({},rows,"k","v",2,False,True,"total")["center"] is None
    known = donut_shares({"total":500},rows[:2],"k","v",0,True,False,"total")
    assert known["center"] is None and [p[2] for p in known["items"]] == [60,25,15]
    zero = donut_shares({},[dict(k="甲",v=0)],"k","v",2,False,True,"")
    assert zero["problem"] and not zero["items"]


def test_share_formats_readable_and_same_placeholder(monkeypatch,tmp_path):
    from terminator.render import chart_docx
    raw = {"m":{"rows":[dict(k="茶",v=60),dict(k="糕",v=25),dict(k="其余",v=15)]}}
    block = dict(type="chart",chart_type="donut",metric="m",rows="rows",label="k",value="v",limit=2,
                 chart_options={"donut_complete":True})
    def render(target):
        return render_table_section(raw,{},SimpleNamespace(id="s",title="读回"),
            {"_output_target":target,"sections":{"s":{"blocks":[block]}}})
    md = render("markdown")
    assert "总量：100" in md and "| 其余（未展示） | 15 | 15% |" in md and "[图表]" not in md
    params = []
    monkeypatch.setattr(chart_docx,"_share_chart",lambda *args: params.append(args) or "ok.png")
    for target in ("html","docx"):
        line = next(line for line in render(target).splitlines() if line.startswith("[图表]"))
        assert render_metric_chart(line,{"chapter":raw},tmp_path)[0] == "ok.png"
    assert params[0] == params[1]
