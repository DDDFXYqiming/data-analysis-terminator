from types import SimpleNamespace

from terminator.render.bullet_charts import bullet
from terminator.render.chart_docx import render_metric_chart
from terminator.render.table_section import render_table_section

CFG=dict(chart_type="bullet",bullet_label="store",bullet_actual="actual",bullet_target="target",
         bullet_lo="lo",bullet_hi="hi")
DATA={"rows":[dict(store="甲",actual=80,target=100,lo=75,hi=110),dict(store="乙",actual=120,target=90,lo=70,hi=99)]}


def test_shared_axis_target_gaps_and_direction():
    m=bullet(DATA,CFG)
    a,b=m["bars"]
    assert m["max"]==120 and a["target"]==100 and b["target"]==90
    assert (a["delta"],a["need"],a["status"],b["delta"],b["need"],b["status"])==(-20,20,"未达",30,0,"达标")
    b,a=bullet(DATA,{**CFG,"bullet_direction":"lower","bullet_sort":"gap"})["bars"]
    assert (a["delta"],a["need"],a["status"],b["delta"],b["need"],b["status"])==(-20,0,"达标",30,30,"未达")


def test_missing_target_zero_and_reversed_range():
    m=bullet({"rows":[dict(store="甲",actual=80),dict(store="乙",actual=-12,target=0),dict(store="丙",actual=0,target=0,lo=5,hi=4)]},CFG)
    a,b,c=m["bars"]
    assert m["min"]==-12 and m["max"]==80
    assert a["actual"]==80 and a["target"] is None and a["status"]=="无目标"
    assert b["target"]==0 and b["need"]==12 and c["target"]==0 and c["status"]=="达标"
    assert c["lo"] is None and "区间缺失或颠倒" in m["note"]


def test_markdown_and_both_static_outputs_share_orientation(monkeypatch,tmp_path):
    from terminator.render import chart_docx
    raw={"m":DATA}
    block=dict(type="chart",metric="m",**CFG,bullet_direction="lower")
    def render(target):
        return render_table_section(raw,{},SimpleNamespace(id="s",title="目标"),
            {"_output_target":target,"sections":{"s":{"blocks":[block]}}})
    md=render("markdown")
    assert "| 甲 | 80 | 100 | -20 | 0 | 达标 | 75–110 |" in md
    assert "| 乙 | 120 | 90 | +30 | 30 | 未达 | 70–99 |" in md
    assert "[图表]" not in md and "越低越好" in md
    calls=[]
    monkeypatch.setattr(chart_docx,"_bullet_chart",lambda *args:calls.append(args) or "ok.png")
    for target in ("html","docx"):
        spec=next(l for l in render(target).splitlines() if l.startswith("[图表]"))
        assert render_metric_chart(spec,{"ch":raw},tmp_path)[0]=="ok.png"
    assert calls[0]==calls[1]
