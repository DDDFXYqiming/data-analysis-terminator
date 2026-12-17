from types import SimpleNamespace

from terminator.render.chart_docx import render_metric_chart
from terminator.render.distribution_charts import boxplot, histogram
from terminator.render.table_section import render_table_section

HIST = dict(chart_type="histogram", hist_value="v")
BOX = dict(chart_type="boxplot", box_label="team", box_low="lo", box_q1="q1", box_median="mid",
           box_q3="q3", box_high="hi", box_outliers="out")
ROWS = [{"v": v} for v in (0, 9, 10, 20, 30, None)]
SAMPLES = [dict(team="甲", lo=1, q1=2, mid=3, q3=4, hi=6, out=[10]),
           dict(team="乙", lo=3, q1=3, mid=3, q3=3, hi=3)]


def test_histogram_preserves_edges_empty_bin_and_excluded_values():
    hist = histogram({"rows": ROWS}, HIST)
    assert [b["n"] for b in hist["bins"]] == [2, 1, 1]
    assert "范围外 1 · 缺失 1" in hist["note"]
    assert [b["n"] for b in histogram({"rows":[r for r in ROWS if r["v"]!=10]}, HIST)["bins"]] == [2,0,1]
    decimal = histogram({"rows":[{"v":.3},{"v":.4}]},{**HIST,"hist_start":.1,"hist_width":.1})
    assert [b["n"] for b in decimal["bins"]] == [0,0,1]
    assert decimal["bins"][2]["label"]=="[0.3, 0.4)"
    assert "箱宽" in histogram({"rows": ROWS},{**HIST,"hist_width":0})["problem"]


def test_histogram_uses_supplied_bucket_counts_and_reports_unknown_exclusion():
    rows=[{"from":20,"to":30,"doc_count":1},{"from":0,"to":10,"doc_count":2},{"from":10,"to":20,"doc_count":1}]
    cfg={**HIST,"rows":"buckets","hist_source":"buckets"}
    a=histogram({"buckets":rows},cfg)
    assert [b["n"] for b in a["bins"]]==[2,1,1] and "缺失 未提供" in a["note"]
    totals={**cfg,"hist_valid_total":"stats.count","hist_all_total":"total"}
    assert "范围外 1 · 缺失 1" in histogram({"buckets":rows,"stats":{"count":5},"total":6},totals)["note"]
    assert "缺桶" in histogram({"buckets":rows[:2],"truncated":True},cfg)["problem"]
    assert "开口桶" in histogram({"buckets":[rows[0],{"from":0,"doc_count":1}]},cfg)["problem"]


def test_boxplot_shows_given_quartiles_constant_group_and_outlier_only():
    result=boxplot({"rows":SAMPLES},BOX)
    a,b=result["groups"]
    assert a["stats"]==[1,2,3,4,6] and a["out"]==[10]
    assert b["stats"]==[3]*5 and b["out"]==[]
    bad=boxplot({"rows":[{**SAMPLES[0],"q3":2},SAMPLES[1]]},BOX)
    assert list(g["name"] for g in bad["groups"])==["乙"] and "甲" in bad["errors"][0]
    assert not boxplot({"rows":SAMPLES},{**BOX,"box_outliers":""})["groups"][0]["out"]


def test_dispatch_uses_identical_data_for_html_docx_and_markdown(monkeypatch,tmp_path):
    from terminator.render import chart_docx
    raw={"hist":{"rows":ROWS},"box":{"rows":SAMPLES}}
    blocks=[dict(type="chart",metric="hist",**HIST),dict(type="chart",metric="box",**BOX)]
    def render(target):
        return render_table_section(raw,{},SimpleNamespace(id="s",title="分布"),
           {"_output_target":target,"sections":{"s":{"blocks":blocks}}})
    md=render("markdown")
    assert "| [0, 10) | 2 |" in md and "| 甲 | 1 | 2 | 3 | 4 | 6 | 10 | — |" in md
    assert "[图表]" not in md
    calls=[]
    monkeypatch.setattr(chart_docx,"_distribution_chart",lambda *args:calls.append(args) or "ok.png")
    for target in ("html","docx"):
        specs=[line for line in render(target).splitlines() if line.startswith("[图表]")]
        assert len(specs)==2
        assert all(render_metric_chart(spec,{"ch":raw},tmp_path)[0]=="ok.png" for spec in specs)
    assert calls[:2]==calls[2:]
