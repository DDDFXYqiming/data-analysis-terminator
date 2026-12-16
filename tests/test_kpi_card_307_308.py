from types import SimpleNamespace

from terminator.render.chart_docx import render_metric_chart
from terminator.render.kpi_card import evaluate
from terminator.render.table_section import render_table_section


def test_period_alignment_and_empty_current():
    rows = [dict(d=f"2026-06-0{i}", n=n, g=g) for i,n,g in
            [(5,5,"A"), (1,1,"A"), (4,4,"A"), (2,2,"A"), (5,999,"B")]]
    cfg = dict(period="d", value="n", points=4, trend=True)
    assert "同一周期有多行" in evaluate(rows,cfg)["problem"]
    cfg.update(group_field="g",group_value="A")
    card = evaluate(rows,cfg)
    assert [n for _,n in card["points"]] == [2,None,4,5]
    assert card["now"] == 5
    rows[0]["n"] = None
    missing = evaluate(rows,cfg)
    assert missing["now"] is None and missing["points"][-1][1] is None


def test_current_baseline_and_direction():
    rows = [dict(t="1月",n=10),dict(t="2月",n=8),dict(t="3月",n=0),dict(t="4月",n=None)]
    block = dict(period="t",value="n",current="2月",baseline="1月",direction="lower")
    card = evaluate(rows,block)
    assert (card["now"],card["delta"],card["rate"],card["verdict"]) == (8,-2,-20,"改善")
    assert evaluate(rows,{**block,"direction":"higher"})["verdict"] == "变差"
    assert evaluate(rows,{**block,"baseline":"3月"})["rate"] is None
    assert evaluate(rows,{**block,"current":"3月","baseline":"4月"})["now"] == 0


def test_report_readable_points_and_image(monkeypatch,tmp_path):
    from terminator.render import chart_docx
    raw = {"m":{"rows":[{"t":"3月","v":5},{"t":"1月","v":2},{"t":"2月","v":None}]}}
    block = dict(type="kpi",metric="m",rows="rows",period="t",value="v",trend=True)
    def render(target):
        return render_table_section(raw,{},SimpleNamespace(id="s",title="读回"),
            {"_output_target":target,"sections":{"s":{"blocks":[block]}}})
    md = render("markdown")
    assert "本期（3月）：**5**" in md and "| 2月 | 缺失 |" in md and "[图表]" not in md
    calls = []
    monkeypatch.setattr(chart_docx,"_kpi_spark",lambda *args: calls.append(args) or "test.png")
    for target in ("html","docx"):
        spec = next(l for l in render(target).splitlines() if l.startswith("[图表]"))
        assert render_metric_chart(spec,{"ch":raw},tmp_path)[0] == "test.png"
    assert calls[0][0] == calls[1][0] == [("1月",2),("2月",None),("3月",5)]
    block["trend"] = False
    assert "本期（3月）" in render("markdown") and "[图表]" not in render("html")
