from copy import deepcopy
import json

import pytest

from terminator.render.ledger_rows import select_ledger_rows
from terminator.render.table_section import display_table
from terminator.render.table_views import joined_months


def fixture():
    return {"complete": True,"rowset_coverage":{"rows":"complete"},
            "_join_view":json.dumps({"keys":["period","area","point"],"measures":["amount","ratio"]}),
            "units":{"amount":"件","ratio":"%"},
            "rows":[{"period":"2026-03","area":"北","point":"001","amount":0,"ratio":3},
                    {"period":"2026-01","area":"南","point":"001","amount":2,"ratio":0},
                    {"period":"2026-02","area":"南","point":"001","amount":None,"ratio":None}]}


def block(**changes):
    return {"rows":"rows","columns":[{"key":"amount","label":"数量"}],"table_view":{
        "mode":"join_months","month_key":"period","month_measures":["amount","ratio"]},**changes}


def test_read_only_exact_rotation_adds_month_without_rekeying_previous_cells():
    source=fixture()
    saved=deepcopy(source)
    _,cols,rows,_,notes=display_table(source,block())
    assert source==saved and not notes
    assert [x["key"] for x in cols[:4]]==["area","point","_month_2026-01_amount","_month_2026-01_ratio"]
    assert cols[2]["label"]=="2026-01 · 数量（件）"
    north,south=rows
    assert north["point"]=="001" and south["point"]=="001" and north["area"]!=south["area"]
    assert (north["_month_2026-01_amount"],north["_month_2026-03_amount"])==(None,0)
    assert (south["_month_2026-01_ratio"],south["_month_2026-02_ratio"])==(0,None)
    source["rows"].append({"period":"2026-04","area":"南","point":"001","amount":9,"ratio":15})
    _,new_cols,new_rows,_,_=display_table(source,block())
    assert new_cols[:len(cols)]==cols
    assert new_rows[1]["_month_2026-04_amount"]==9 and new_rows[0]["_month_2026-04_amount"] is None


@pytest.mark.parametrize("change,match",[
    (lambda d:d.update(_join_view=json.dumps({"keys":["period","area","point"],"measures":[]})),"已发布"),
    (lambda d:d.pop("_join_view"),"重新取真实数据"),
    (lambda d:d["rowset_coverage"].clear(),"重新取真实数据"),
    (lambda d:d.update(complete=False),"重新取真实数据"),
    (lambda d:d.update(truncatedRowSets=["rows"]),"重新取真实数据"),
    (lambda d:d["rows"][0].update(period="202603"),"YYYY-MM"),
    (lambda d:d["rows"][0].update(period="2026-13"),"YYYY-MM"),
    (lambda d:d["rows"][0].update(point=1),"非文本"),
    (lambda d:d["rows"][0].update(amount="0"),"并非数值"),
    (lambda d:d["rows"].append(d["rows"][0]),"第 1 和 4 行"),
])
def test_refuses_unknown_private_incompatible_and_repeated_identity(change,match):
    d=fixture();change(d)
    with pytest.raises(ValueError,match=match):
        display_table(d,block())


def test_no_implicit_trimming_even_if_requested_by_view_or_old_table_configuration():
    d=fixture()
    with pytest.raises(ValueError,match="正文行数上限"):
        display_table(d,block(limit=1))
    with pytest.raises(ValueError,match="取消正文行筛选"):
        joined_months(d,block(row_filter={"key":"amount","op":"gt","value":0}),block()["table_view"])
    d["rows"]=[{"period":f"{2000+k//12:04}-{k%12+1:02}","area":"北","point":"001","amount":k,"ratio":0}
               for k in range(41)]
    with pytest.raises(ValueError,match="未裁剪"):
        display_table(d,block())


def test_display_only_metadata_cannot_be_selected_as_a_ledger_row_set():
    with pytest.raises(ValueError,match="不是可写入工作表的行列表"):
        select_ledger_rows(fixture(),{"rows":"_join_view","strict_row_source":True,"limit_unbounded":True})
