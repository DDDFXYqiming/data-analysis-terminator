from types import SimpleNamespace

from terminator.render.chart_docx import render_metric_chart
from terminator.render.state_grids import calendar, cohort
from terminator.render.table_section import render_table_section

DAYS = [dict(date="2024-02-01",value=0),dict(date="2024-02-29",value=4),
        dict(date="2024-02-29",value=3),dict(date="2024-03-01",value=1)]
CAL = dict(chart_type="calendar",cal_from="2024-02-01",cal_to="2024-03-01",cal_cutoff="2024-03-01")
COHORT = [dict(cohort="2024-01",age=2,cohort_size=10,retained=0,observation_status="complete"),
          dict(cohort="2024-02",age=2,cohort_size=5,retained=99,observation_status="pending"),
          dict(cohort="2024-01",age=10,cohort_size=10,retained=None,observation_status="pending"),
          dict(cohort="2024-01",age=1,cohort_size=10,retained=4,observation_status="complete"),
          dict(cohort="2024-02",age=1,cohort_size=5,retained=3,observation_status="complete")]


def day(model,date):
    return next((head,c["state"],c["label"]) for r in model["body"] for head,c in zip(model["headers"],r["cells"]) if c["sub"]==date)


def test_leap_day_zero_missing_and_cutoff():
    mon=calendar({"rows":DAYS},CAL)
    assert day(mon,"2024-02-01")==("周四","observed","0")
    assert day(mon,"2024-02-29")==("周四","observed","7")
    assert day(mon,"2024-02-02")==("周五","missing","缺记录")
    sun=calendar({"rows":DAYS},{**CAL,"cal_week":"sun","cal_cutoff":"2024-02-20"})
    assert sun["headers"][0]=="周日" and sun["high"]==0
    assert day(sun,"2024-03-01")==("周五","pending","待观察")
    assert day(calendar({},CAL),"2024-02-01")==("周四","missing","缺记录")


def test_cohort_sort_denominators_and_pending_ages():
    model=cohort({"rows":COHORT},{})
    assert model["headers"]==["第 1 月","第 2 月","第 10 月"]
    assert [[c["label"] for c in r["cells"]] for r in model["body"]]==[
        ["40%","0%","待观察"],["60%","待观察","缺记录"]]
    assert model["body"][0]["cells"][0]["sub"]=="4/10"
    assert cohort({"rows":COHORT},{"cohort_display":"count"})["high"]==4
    duplicate=cohort({"rows":[*COHORT,{**COHORT[0],"age":4,"cohort_size":12}]},{})
    assert duplicate["body"][0]["cells"][0]["state"]=="missing" and "原人数冲突" in duplicate["note"]


def test_report_exports_typed_cells_and_same_static_chart_data(monkeypatch,tmp_path):
    from terminator.render import chart_docx
    raw={"days":{"rows":DAYS},"visits":{"rows":COHORT}}
    blocks=[dict(type="chart",metric="days",**CAL),dict(type="chart",metric="visits",chart_type="cohort")]
    def render(target):
        return render_table_section(raw,{},SimpleNamespace(id="s",title="日期"),
            {"_output_target":target,"sections":{"s":{"blocks":blocks}}})
    md=render("markdown")
    assert "2024-02-29：7" in md and "2024-02-02：缺记录" in md and "40%（4/10）" in md and "待观察" in md
    assert "[图表]" not in md
    calls=[]
    monkeypatch.setattr(chart_docx,"_state_grid",lambda *args:calls.append(args) or "ok.png")
    for target in ("html","docx"):
        specs=[l for l in render(target).splitlines() if l.startswith("[图表]")]
        assert len(specs)==2
        assert all(render_metric_chart(s,{"ch":raw},tmp_path)[0]=="ok.png" for s in specs)
    assert calls[:2]==calls[2:]
