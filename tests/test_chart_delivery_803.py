from pathlib import Path
from types import SimpleNamespace

from matplotlib.axes import Axes
from PIL import Image

from terminator.render import chart_docx
from terminator.render.matrix_chart import view, word_panels
from terminator.render.table_section import render_table_section


def test_matrix_axes_exact_top_n_and_unknown_not_zero():
    data={"items":[{"region":r,"period":p,"amount":n} for r,p,n in (
        ("North","10月",8),("East","10月",1),("South","2月",6),
        ("North","2月",2),("North","1月",0),("East","1月",1),("Zero","1月",0),
        ("Zero","2月",0),("Zero","10月",0))]}
    cfg={"rows":"items","row_key":"region","col_key":"period","value":"amount","unit":"件",
         "chart_options":{"matrix_top_n":2}}
    raw=view(data,cfg)
    assert raw.rows==["North","South"] and raw.cols==["1月","2月","10月"]
    assert raw.values==[[0,2,8],[None,6,None]] and raw.bounds==(0,8)
    cfg["chart_options"]={"matrix_scale":"row_percent"}
    normalized=view(data,cfg)
    assert normalized.values[normalized.rows.index("North")]==[0,20,80]
    assert normalized.values[normalized.rows.index("South")]==[None,None,None]
    assert normalized.values[normalized.rows.index("Zero")]==[None,None,None]
    assert normalized.unit=="%" and normalized.bounds==(0,100)
    assert "分母未知" in normalized.note and "无正分母" in normalized.note
    assert all(n is None for row in view({**data,"complete":False},cfg).values for n in row)


def test_word_matrix_uses_common_full_scale_and_slices_inside_one_chart(tmp_path, monkeypatch):
    data={"items":[{"axis":"A","p":f"{i}月","n":i} for i in range(1,11)]}
    block={"type":"chart","metric":"m","chart_type":"heat","title":"Matrix","row_key":"axis","col_key":"p",
           "value":"n","rows":"items","unit":"元"}
    assert len(word_panels(view(data,block),16))==2
    config={"_output_target":"docx","_chart_paper_width":16,"sections":{"s":{"blocks":[block]}}}
    text=render_table_section({"m":data},{},SimpleNamespace(id="s",title="Report"),config)
    marked=[p for p in text.splitlines() if p.startswith("[图表]")]
    assert len(marked)==2
    hits=[]
    draw=chart_docx.heat
    def track(*args,**kwargs):
        hits.append((args[:3],kwargs))
        return draw(*args,**kwargs)
    monkeypatch.setattr(chart_docx,"heat",track)
    for tag in marked:
        path,_=chart_docx.chart_for_placeholder(tag,{"c":{"m":data}},tmp_path)
        with Image.open(Path(path)) as im:
            assert im.width>500 and im.height>400
    assert [p[0][1] for p in hits]==[[f"{i}月" for i in range(1,10)],["10月"]]
    assert [p[1]["bounds"] for p in hits]==[(0,10),(0,10)]
    assert all(p[1]["unit"]=="元" and p[0][0]==["A"] for p in hits)


def test_facet_line_plots_real_values_and_shared_axes(tmp_path, monkeypatch):
    rows=[{"p":p,"team":g,"n":n} for p,g,n in (("1月","A",2),("2月","A",8),("1月","B",6),("2月","B",4))]
    axes=[]
    rendered=[]
    original=Axes.plot
    def track(ax, xp, yp,*args,**kwargs):
        axes.append(ax)
        rendered.append((kwargs["label"],list(xp),list(yp)))
        return original(ax,xp,yp,*args,**kwargs)
    monkeypatch.setattr(Axes,"plot",track)
    marker="[图表] m|items|p|n|line|Facets||series_field=team|line_layout=facet|facet_scale=shared|facet_marks=latest_change|unit=件"
    path,_=chart_docx.chart_for_placeholder(marker,{"c":{"m":{"items":rows}}},tmp_path)
    assert Path(path).is_file()
    assert rendered==[("A",["1月","2月"],[2,8]),("B",["1月","2月"],[6,4])]
    assert axes[0].get_shared_y_axes().joined(*axes)
    assert any("环比 +300.0%" in box.get_text() for box in axes[0].texts)
