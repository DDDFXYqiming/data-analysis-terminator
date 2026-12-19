from copy import deepcopy

from openpyxl import load_workbook
from openpyxl.utils.cell import range_to_tuple

from terminator.render.xlsx_ledger import render_ledger


def fixture():
    columns = [{"key":"label","label":"分类"},{"key":"count","label":"数量"}]
    metrics = {
        "total": {"rows":[{"label":"甲","count":2},{"label":"乙","count":1}],"actual_empty":[]},
        "months":{"points":[{"label":"2026-02","count":1},{"label":"2026-03","count":2}],"items":[{"count":99}]},
    }
    cfg = {
        "ledger_filename":"表册.xlsx",
        "ledger_directory": True,
        "ledgers": {
            "summary":{"metric":"total","sheets":[
                {"sheet_name":"目录","rows":"rows","columns":columns,"limit":1},
                {"sheet_name":"空但有表头","rows":"actual_empty","columns":columns,
                 "row_filter":{"key":"count","op":"gte","value":1}},
            ]},
            "time":{"metric":"months","sheets":[
                {"sheet_name":"O'Brien 时段","rows":"points","columns":columns},
                {"sheet_name":"缺行集","rows":"nonexistent.list","columns":columns},
                {"sheet_name":"旧回退","rows":"unknown","columns":[{"key":"missing_column","label":"缺失字段"}]},
            ]},
        },
        "content_templates":{"sections":{
            "detail":{"blocks":[
                {"metric":"months","type":"table","ledger_only":True,"ledger_append":True,
                 "ledger_sheet":"O'Brien 时段","rows":"points","columns":columns,"limit":1,
                 "row_filter":{"key":"count","op":"gte","value":2}},
                {"metric":"total","type":"table","ledger_only":True,
                 "ledger_sheet":"目录","rows":"rows","columns":columns},
                {"metric":"old_missing","type":"table","ledger_only":True,
                 "ledger_sheet":"未跑","rows":"rows","columns":columns},
            ]},
        }},
    }
    profile = {
        "data":{"target_month":"202603"},
        "metrics":{"metrics":[{"id":"total","module":"terms_distribution"},
                              {"id":"months","module":"date_histogram","scope":"all"}]},
        "render":cfg,
        "report":{"chapters":[{"id":"c","number":1,"title":"运营","sections":[
            {"id":"summary","title":"概览","renderer":"table_section","metrics":["total"]},
            {"id":"detail","title":"分期","renderer":"table_section","metrics":["months"]},
        ]}]},
    }
    return {"report_focus_month":"2026-03","metric_results":metrics}, profile


def linked(book, cell):
    assert cell.hyperlink and cell.hyperlink.target is None
    sheet, (_, minrow, _, _) = range_to_tuple(cell.hyperlink.location)
    assert sheet.replace("''", "'") in book.sheetnames
    return book[sheet.replace("''", "'")], minrow


def test_directory_is_opt_in_and_links_to_original_or_appended_headers(tmp_path):
    data, profile = fixture()
    before = deepcopy(profile)
    render = profile["render"]
    path = tmp_path/"enabled.xlsx"
    assert render_ledger(data, render, path, full_profile=profile) == path
    book = load_workbook(path)
    # The provisioned business sheet called 目录 stays untouched.
    assert book.sheetnames == ["目录1", "目录", "空但有表头", "O'Brien 时段", "缺行集", "旧回退"]
    assert list(book["目录"].values) == [("分类","数量"),("甲",2)]
    catalog = book["目录1"]
    assert catalog["A2"].value == "目录"
    original, header = linked(book, catalog["A2"])
    assert original.cell(header, 1).value == "分类" and original.cell(header+1, 2).value == 2
    vals = list(catalog.values)[1:]
    assert vals[0][4] == "2026-03（报告目标月）" and vals[0][6:9] == (1,2,"1.1 概览")
    assert "未写入全部可用行" in vals[0][-1]
    assert vals[1][6:8] == (0,0) and vals[1][-1] == "所选口径没有数据行"
    assert vals[2][5] == "指标配置：全范围；最多 500 行" and vals[2][6:9] == (2,2,"1.2 分期")
    assert vals[3][6:9] == (1,None,"1.2 分期") and "工作表单独筛选" in vals[3][5]
    append, header = linked(book, catalog["A5"])
    assert append.title == "O'Brien 时段" and header == 5 and append.cell(header + 1,1).value == "2026-03"
    assert "找不到配置行集" in vals[4][-1]
    assert "沿用既有回退到 items" in vals[5][-1] and "missing_column" in vals[5][-1]
    assert catalog["A8"].hyperlink is None and "重名" in vals[6][-1]
    assert catalog["A9"].hyperlink is None and "缺少指标结果" in vals[7][-1]
    cfg = {**render,"ledger_directory":False}
    off = tmp_path/"disabled.xlsx"
    render_ledger(data, cfg, off, full_profile=profile)
    baseline = load_workbook(off)
    assert baseline.sheetnames == book.sheetnames[1:]
    assert [list(baseline[n].values) for n in baseline.sheetnames] == [list(book[n].values) for n in baseline.sheetnames]
    assert profile == before


def test_directory_lists_omissions_without_fabricating_business_sheets(tmp_path):
    render = {"ledger_directory": True, "content_templates":{"sections":{"s":{"blocks":[
        {"metric":"absent","ledger_only":True,"ledger_sheet":"保留缺项"},
    ]}}}}
    path = tmp_path/"missing.xlsx"
    assert render_ledger({"metric_results":{}}, render, path) == path
    book = load_workbook(path)
    assert book.sheetnames == ["目录"] and book["目录"]["A2"].hyperlink is None
    assert book["目录"]["J2"].value == "缺少指标结果"
    assert render_ledger({"metric_results":{}}, {"ledger_directory": True}, tmp_path/"none.xlsx") is None
