from __future__ import annotations

from collections import Counter
import os
from pathlib import Path
from uuid import uuid4

import pytest
from docx import Document
from lxml import html
from openpyxl import load_workbook

from scripts.seed_rank_windows_sample import FIRST, GAP, LIMITED, SECOND, SHEET, seed, write_csv
from terminator.agent_core import TerminatorAgent
from terminator.api.profiles_io import write_profile
from terminator.config.profile import read_profile
from terminator.data import dataset
from terminator.render.table_rank_window import rank_window, select_rank_window
from terminator.render.table_section import display_table

FIRST_CONFIG = {"start": 1, "stop": 2, "ties": "competition", "identity": "key"}
BLOCK = {"type":"table","rows":"items","table_order":{"key":"score","direction":"desc"},
         "table_rank_window": FIRST_CONFIG, "limit": 1}
DATA = {"complete":True,"approximate":False,"engine":"duckdb","groups":5,"items":[
    {"key":"001","label":"同名","score":6}, {"key":"A","label":"领先","score":7},
    {"key":"002","label":"同名","score":6}, {"key":"0","label":"真零","score":0},
    {"key":"M","label":"未供","score":None},
]}


def keys(result):
    return [r["key"] for r in result.rows]


def window(start=1, stop=None, ties="competition"):
    return BLOCK | {"table_rank_window":FIRST_CONFIG | {"start": start, "stop": stop, "ties": ties}}


def test_capture_bounds_skip_only_unrankable_values_never_trim_group():
    before = select_rank_window(DATA, window(1,2))
    assert keys(before) == ["A","001","002"]
    assert all(any(r is source for source in DATA["items"]) for r in before.rows)
    assert "空白 1" in before.note and "同名次" in before.note
    assert keys(select_rank_window(DATA, window(3))) == ["0"]
    gap = select_rank_window(DATA, window(3,3))
    assert not gap.rows and "跳号空档" in gap.note
    insufficient = select_rank_window(DATA, window(6))
    assert not insufficient.rows and "不足" in insufficient.note
    pos = select_rank_window(DATA, window(1,2,"position"))
    assert keys(pos) == ["A","001"] and "边界有同分" in pos.note
    assert keys(select_rank_window(DATA, window(3,None,"position"))) == ["002","0"]
    assert [r["key"] for r in display_table(DATA, window(1,2))[2]] == ["A","001","002"]
    asc = window(1,2) | {"table_order":{"key":"score","direction":"asc"}}
    assert keys(select_rank_window(DATA, asc)) == ["0","001","002"]
    boundary = window(1,2) | {"row_filter":{"key":"score","op":"gte","value":6}}
    assert keys(select_rank_window(DATA, boundary)) == ["A","001","002"]


@pytest.mark.parametrize("meta", [
    {"complete":False},{"approximate":True},{"truncated":True},{"groups":100},{"engine":None},
    {"rowset_coverage":{"items":"limited"}},
])
def test_cannot_rank_incomplete_source(meta):
    actual = select_rank_window(DATA | meta,BLOCK)
    assert not actual.rows and "未对部分结果排位" in actual.note


def test_explicit_result_and_keys_no_fallback():
    assert "未回退" in select_rank_window({"rows":DATA["items"]},BLOCK).note
    assert "稳定对象键" in select_rank_window(DATA | {"items":[DATA["items"][0]]*5},BLOCK).note
    detail = BLOCK | {"detail_fields":["evidence"]}
    with pytest.raises(ValueError,match="不与分组视图、下钻或仅台账混用"):
        rank_window(detail)
    with pytest.raises(ValueError,match="不能小于"):
        rank_window(window(3,2))
    ranked = {"rankSeries":True,"status":"ok","ranked":5,"ranking":DATA["items"]}
    assert keys(select_rank_window(ranked, BLOCK | {"rows":"ranking"})) == ["A","001","002"]


def table_cells(path, ext):
    if ext == "docx":
        return [[[c.text for c in r.cells] for r in t.rows] for t in Document(path).tables]
    return [[[c.text_content().strip() for c in r.xpath("./th|./td")] for r in t.xpath(".//tr")]
            for t in html.parse(str(path)).xpath("//table")]


def verify_final_files(paths: dict[str, Path], version: int):
    main = [
        [["对象键","累计量"],["A001","7"],["A002","6"],["A003","6"]],
        [["对象键","对象名称","累计量"],["A004","榆树","0"]],
    ] if version == 1 else [
        [["对象键","累计量"],["A004","12"],["A003","10"]],
        [["对象键","对象名称","累计量"],["A001","云杉","7"],["A002","松林","6"],["A006","石楠","5"]],
    ]
    more = [] if version == 1 else [[["对象键","累计量"],["A001","7"]]]
    for extension in ("docx","html"):
        assert table_cells(paths[extension], extension)==main+more
    doc = Document(paths["docx"])
    lines = [p.text.strip() for p in doc.paragraphs]
    assert any(FIRST in line and "1-1" in line for line in lines)
    assert any(SECOND in line and "1-2" in line for line in lines)
    assert any("所选名次处于并列跳号空档" in line for line in lines) == (version == 1)
    assert any(LIMITED in line for line in lines) and any("未对部分结果排位" in line for line in lines)
    assert not any(LIMITED in line and "1-3" in line for line in lines)
    assert any(GAP in line and "1-3" in line for line in lines) == (version == 2)
    md = paths["markdown"].read_text()
    assert "未对部分结果排位" in md and "排序值空白 1 个，不按 0 排位" in md
    book = load_workbook(paths["ledger"])
    assert book.sheetnames == ["目录", SHEET]
    assert book["目录"]["A2"].hyperlink.location == f"'{SHEET}'!A1"
    dd = dict((r[0],r[-1]) for r in list(book[SHEET].values)[1:])
    assert dd == ({"A001":7,"A002":6,"A003":6,"A004":0,"A005":None} if version == 1 else
                  {"A001":7,"A002":6,"A003":10,"A004":12,"A005":None,"A006":5})
    book.close()


def test_true_duckdb_word_html_xlsx_rank_window_groups_and_reconciliation(tmp_path):
    profile = tmp_path/"profiles"/"rank"
    assert seed(profile)["rowCount"]==5
    cfg = read_profile(str(profile))
    blocks = cfg["render"]["content_templates"]["sections"]["s"]["blocks"]
    for block, (start,stop) in zip(blocks, ((1, 2), (3, None))):
        block["table_rank_window"]={"start":start,"stop":stop,"ties":"competition","identity":"object_code"}
    write_profile(profile, {"render":cfg["render"]})

    def validate(version):
        agent = TerminatorAgent()
        outputs = agent.generate_report(tmp_path / f"v{version}", profile_path=str(profile))
        verify_final_files(outputs, version)
        receipts = agent.last_finding_review["artifactChecks"]
        assert len(receipts) == 8 and {r["status"] for r in receipts} == {"verified"}, receipts
        counts = Counter((r["format"],r["table"],r["rows"]) for r in receipts)
        work = 5 if version == 1 else 6
        initial, tail = (3,1) if version == 1 else (2,3)
        assert counts[("docx",FIRST,initial)] == counts[("html",SECOND,tail)] == counts[("xlsx",FIRST,work)] == 1

    validate(1)
    incoming = tmp_path/"next.csv"
    write_csv(incoming,next_period=True)
    v = dataset.import_local(profile,cfg["data"],incoming,replace=False,expected=1)["dataset"]
    assert (v["version"],v["rowCount"]) == (2,8)
    validate(2)


def test_elasticsearch_provides_complete_ranking_rows_without_counting_null_as_zero():
    url = os.getenv("DAT_TEST_ES_URL")
    if not url:
        pytest.skip("real ES parity is optional; set DAT_TEST_ES_URL for the isolated test instance")
    from elasticsearch import Elasticsearch
    from elasticsearch.helpers import bulk
    from terminator.analysis.metrics.execution import execute_metrics

    index = "dat-test-rank-windows-" + uuid4().hex
    types = {"key":"keyword","value":"integer"}
    metric = {"id":"rank_source","module":"aggregate","dimensions":[{"key":"key","field":"key"}],
              "measures":[{"key":"score","op":"sum","field":"value","precision":0}]}
    with Elasticsearch(url) as es:
        es.indices.create(index=index,settings={"number_of_replicas":0},
                          mappings={"properties":{name:{"type": typ} for name,typ in types.items()}})
        try:
            bulk(es, [{"_index": index, "_source":{"key":r["key"],"value":r["score"]}} for r in DATA["items"]], refresh=True)
            ctx = {"es_index":index,"data_profile":{"engine":"elasticsearch","field_types":types}}
            frozen = execute_metrics(es, ("rank_source",), [metric], ctx)["rank_source"]
            assert keys(select_rank_window(frozen,window(1,2))) == ["A","001","002"]
            assert keys(select_rank_window(frozen,window(3))) == ["0"]
            partial = execute_metrics(es, ("rank_source",), [metric | {"limit": 1}], ctx)["rank_source"]
            assert not select_rank_window(partial,window(1,2)).rows
        finally:
            es.indices.delete(index=index)
