from types import SimpleNamespace

from terminator.render.chart_docx import render_metric_chart
from terminator.render.paired_points import collect_pairs, diameter
from terminator.render.table_section import render_table_section


def test_rows_overlap_and_limits():
    data = {"rows":[dict(x=x,y=y) for x,y in [(1,2),(1,5),(3,0),(None,4),(1,2)]]}
    points, accepted, rejected, sized, _, _ = collect_pairs(data,dict(scatter_x="x",scatter_y="y",limit=3))
    assert [(p[0],p[1],p[-1]) for p in points] == [(1,2,2),(1,5,1),(3,0,1)]
    assert (accepted,rejected,sized) == (4,1,False)


def test_bubble_mapping_keeps_negative_zero_and_missing_distinct():
    cfg = dict(scatter_x="x",scatter_y="y",scatter_size="size")
    data = {"rows":[dict(x=i,y=0,size=s) for i,s in enumerate([1,4,9,0,-1,None])]}
    points, _, _, sized, scale, _ = collect_pairs(data,cfg)
    assert sized and scale == 9
    assert [p[4] for p in points] == [1,4,9,0,-1,None]
    assert [diameter(p[4],scale)/2 for p in points[:3]] == [6,12,18]
    assert collect_pairs(data,{**cfg,"scatter_size_cap":4})[-1] == 1


def test_report_has_same_image_input_and_readable_pairs(monkeypatch,tmp_path):
    from terminator.render import chart_docx
    raw = {"m":{"rows":[{"p":"A","x":2,"y":0,"n":0},{"p":"B","x":2,"y":0,"n":-1},{"p":"C","x":None,"y":4}]}}
    cfg = dict(type="chart",chart_type="scatter",metric="m",scatter_x="x",scatter_y="y",scatter_id="p",scatter_size="n")
    def render(target):
        return render_table_section(raw,{},SimpleNamespace(id="s",title="配对"),
            {"_output_target":target,"sections":{"s":{"blocks":[cfg]}}})
    md = render("markdown")
    assert "| 2 | 0 | A | 样本 | 0 | 2 |" in md and "负值，不编码" in md and "排除 1 行" in md and "[图表]" not in md
    calls = []
    monkeypatch.setattr(chart_docx,"_paired_chart",lambda *args: calls.append(args) or "ok.png")
    for target in ("html","docx"):
        line = next(line for line in render(target).splitlines() if line.startswith("[图表]"))
        assert render_metric_chart(line,{"chapter":raw},tmp_path)[0] == "ok.png"
    assert calls[0] == calls[1]
