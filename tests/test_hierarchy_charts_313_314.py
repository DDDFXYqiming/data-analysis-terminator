from types import SimpleNamespace

from terminator.render.chart_docx import render_metric_chart
from terminator.render.hierarchy_charts import hierarchy
from terminator.render.table_section import render_table_section


def test_paths_and_explicit_subtotal():
    cfg = dict(chart_type="treemap",hier_parent="p",hier_child="c",hier_value="n",hier_mark_field="kind")
    data = {"rows":[dict(p="东",c="线上",n=30),dict(p="东",c="门店",n=20),dict(p="西",c="线上",n=50),
                    dict(p="东",n=50,kind="subtotal"),dict(p="西",c="零值",n=0),dict(p="西",c="负",n=-1)]}
    x=hierarchy(data,cfg)
    assert x["root"]["value"]==100
    assert (x["subtotal"],x["invalid"],x["zero"])==(1,1,1)
    east,west=x["root"]["children"]
    assert east["value"]==west["value"]==50
    assert east["children"][0]["id"]!=west["children"][0]["id"]


def test_report_keeps_global_denominator_and_missing_path(monkeypatch,tmp_path):
    from terminator.render import chart_docx
    rows=[dict(p=a,c=b,m=m,n=n) for a,b,m,n in [("食品","果","甲",30),("食品","果","乙",10),
        ("食品","茶","甲",20),("日用","纸","丙",40)]]
    raw={"m":{"rows":rows}}
    block=dict(type="chart",chart_type="sunburst",metric="m",hier_parent="p",hier_child="c",hier_leaf="m",hier_value="n")
    def render(target):
        return render_table_section(raw,{},SimpleNamespace(id="s",title="核对"),
            {"_output_target":target,"sections":{"s":{"blocks":[block]}}})
    md=render("markdown")
    assert "食品 / 果 / 甲 | 30 | 75% | 30%" in md and "食品 / 茶 / 甲 | 20 | 100% | 20%" in md
    assert "[图表]" not in md
    rows.append(dict(p="食品",c="果",n=5))
    raw["m"]["truncated"]=True
    md=render("markdown")
    assert "未分类（空值） | 5 | 11.11% | 4.76%" in md and "占已返回" in md
    calls=[]
    monkeypatch.setattr(chart_docx,"_hierarchy_chart",lambda *args: calls.append(args) or "ok.png")
    for target in ("html","docx"):
        spec=next(l for l in render(target).splitlines() if l.startswith("[图表]"))
        assert render_metric_chart(spec,{"ch":raw},tmp_path)[0]=="ok.png"
    assert calls[0]==calls[1]
