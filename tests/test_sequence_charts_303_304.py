from types import SimpleNamespace

from terminator.render.chart_docx import render_metric_chart
from terminator.render.sequence_charts import funnel, waterfall
from terminator.render.table_section import render_table_section


def test_funnel_sort_review_and_zero():
    rows = [
        dict(step="付款",step_index=3,count=10),
        dict(step="浏览",step_index=1,count=100),
        dict(step="加购",step_index=2,count=40),
    ]
    assert funnel({"rows":rows},{})[0] is False
    ok, incomplete, out = funnel({"rows":rows,"step_count":3,"final_rate":10},{})
    assert ok and not incomplete
    assert [x[0] for x in out] == ["浏览","加购","付款"]
    assert [x[3:] for x in out] == [(None,None,100),(60,40,40),(30,25,10)]
    rows[0]["count"] = rows[2]["count"] = 0
    _, incomplete, out = funnel({"rows":rows},{"sequence_confirmed":True,"sequence_incomplete":True})
    assert incomplete and out[-1][-2:] == (None,0)


def test_waterfall_known_remainder_cross_zero_and_mismatch():
    data = dict(before_total=100,after_total=120,rows=[dict(group=g,delta=d) for g,d in [("甲",30),("乙",-15),("丙",5)]])
    steps, problem, partial, diff = waterfall(data,{"limit":2})
    assert not problem and not partial and diff == 0
    assert [x[:4] for x in steps][1:4] == [("甲",30,100,130),("乙",-15,130,115),("其余",5,115,120)]
    assert waterfall({**data,"after_total":121},{})[-1] == 1
    assert len(waterfall({**data,"truncated":True},{"limit":2})[0]) == 4
    crossing = {"before_total":5,"after_total":-3,"rows":[dict(group="跨零",delta=-8)]}
    assert waterfall(crossing,{})[0][1][3] == -3


def test_text_and_images_share_same_sequence_configuration(monkeypatch,tmp_path):
    from terminator.render import chart_docx
    raw = {"m":{"rows":[dict(step="先",step_index=1,count=100),dict(step="后",step_index=2,count=0)]}}
    chart = dict(type="chart",chart_type="funnel",metric="m",rows="rows",sequence_confirmed=True,sequence_incomplete=True)
    def render(target):
        return render_table_section(raw,{},SimpleNamespace(id="s",title="核对"),
            {"_output_target":target,"sections":{"s":{"blocks":[chart]}}})
    md = render("markdown")
    assert "观察窗口不足" in md and "| 后 | 0 | 100 | 0% | 0% |" in md and "[图表]" not in md
    calls = []
    monkeypatch.setattr(chart_docx,"_sequence_chart",lambda *args: calls.append(args) or "ok.png")
    for target in ("html","docx"):
        line = next(line for line in render(target).splitlines() if line.startswith("[图表]"))
        assert render_metric_chart(line,{"chapter":raw},tmp_path)[0] == "ok.png"
    assert calls[0] == calls[1]
