from collections import defaultdict
from difflib import SequenceMatcher
from fractions import Fraction
from random import Random

import pytest

from terminator.analysis.metrics.result_contract import describe
from terminator.analysis.metrics.standalone import similar_review as similarity
from terminator.analysis.metrics.standalone.duplicate_exact import ExactPolicy
from terminator.analysis.metrics.standalone.duplicate_groups import _cluster_candidates

FIELDS = dict(region="keyword", entity_id="keyword", topic="keyword", period="keyword", content="text")
BASE = {similarity.SUMMARY: True, similarity.BUDGETED: True, "similarity_threshold": .78,
        "duplicate_window": "per_month", "duplicate_month_field": "period", "min_chars": 2, "top_size": 1}


def row(grid, body, *, region="地区A", month="2026-02"):
    return dict(region=region, entity_id=grid, topic="合成主题", period=month, content=body)


def run(records, **opts):
    params = dict(BASE, **opts)
    policy = ExactPolicy.parse(params)
    rules = similarity.Rules.parse(params, policy, {"field_types": FIELDS})
    collector = similarity.Review(rules, None, policy.min_chars)
    try:
        for start in range(0, len(records), 7):
            for source in records[start:start+7]:
                collector.add({}, source)
        return collector.finish(_cluster_candidates)
    finally:
        collector.close()


def distant(a, b):
    # Full matrix, independent from the product's rolling row.
    matrix = [[i+j for j in range(len(b)+1)] for i in range(len(a)+1)]
    for i in range(1, len(a)+1):
        for j in range(1, len(b)+1):
            matrix[i][j] = min(matrix[i-1][j] + 1, matrix[i][j-1] + 1,
                               matrix[i-1][j-1] + (a[i-1] != b[j-1]))
    return 1 - Fraction(matrix[-1][-1], max(len(a),len(b)))


def displayed(oracle_rows):
    return {(province,f"未公开组 {i:03d}",theme,month): value
            for i, ((province,_,theme,month),value) in enumerate(oracle_rows.items(),1)}


def oracle(records, *, adjacent=False, threshold=.78):
    partitions = defaultdict(set)
    for r in records:
        key = tuple(r[k] for k in ("region","entity_id","topic","period"))
        if all(key):
            partitions[key].add(r["content"] if adjacent else "".join(r["content"].split()))
    output = {}
    for key, contents in sorted(partitions.items()):
        vals = sorted(contents)
        if adjacent:
            good = [distant(a,b) for a,b in zip(vals,vals[1:])]
            scores = [float(s) for s in good if s > Fraction(str(threshold))]
            runs = 0
            last = False
            for value in good:
                now = value > Fraction(str(threshold))
                runs += now and not last
                last = now
        else:
            heads, scores = [], []
            used = set()
            for val in vals:
                for i, head in enumerate(heads):
                    score = SequenceMatcher(None,val,head).ratio()
                    if score >= threshold:
                        scores.append(score)
                        used.add(i)
                        break
                else:
                    heads.append(val)
            runs = len(used)
        output[key] = (runs, runs+len(scores), len(scores), len(scores), max(scores,default=None))
    return output


@pytest.mark.parametrize("adjacent", [False,True])
def test_many_groups_and_one_skewed_bucket_ignore_sample_limit_and_input_order(adjacent):
    rng = Random(854)
    skew = [row("PRIVATE-GRID-854-SKEW","SYNTHETIC_854_"+"".join(rng.choices("abcdefghijk",k=8))) for _ in range(145)]
    small = [row(f"PRIVATE-GRID-854-{i:04}",x) for i in range(210) for x in ("SYNTHETIC_854_abc", "SYNTHETIC_854_abd")]
    records = [*skew,*small,small[-1],row("", "SYNTHETIC_854_SECRET")]
    args = {similarity.METHOD:similarity.ADJACENT} if adjacent else {}
    rng.shuffle(records)
    result = run(records,**args)
    expected = oracle(records,adjacent=adjacent)
    rows = result["similar_partition_rows"]
    fields = (*similarity.SUMMARY_COUNTS,"max_similarity")
    actual = {tuple(r[k] for k in similarity.GROUP):tuple(r[k] for k in fields) for r in rows}
    assert actual == displayed(expected)
    total = result["similar_review"]
    assert total["status"] == "ok" and (total["exact_copies"], total["missing_key"]) == (1,1)
    assert total["candidate_pairs"] == sum(x[3] for x in expected.values())
    assert total["candidate_groups"] == sum(x[0] for x in expected.values())
    assert total["work_units"] <= total["work_limit"]
    assert total["compared"] == total["completed_texts"] == 565
    assert max(v[4] for v in expected.values() if v[4] is not None)==result["similar_dimension_rows"][0]["max_similarity"]
    more = run(records[::-1],**args,top_size=12)
    assert more["similar_dimension_rows"]==result["similar_dimension_rows"] and more["similar_partition_rows"]==rows
    assert more["similar_review"]["work_units"]==total["work_units"]
    assert len(result["similar_pair_samples"]) == 1 and len(more["similar_pair_samples"])==12
    assert result["similar_review"]["display_omitted"]==total["candidate_pairs"]-1
    for product in (result,more):
        assert "SYNTHETIC_854_" not in str(product) and "PRIVATE-GRID-854-" not in str(product)
        score_by_alias = {r["grid"]:r["max_similarity"] for r in product["similar_partition_rows"]}
        for sample in product["similar_pair_samples"]:
            assert sample["similarity"] <= score_by_alias[sample["grid"]]
    contracts=describe("duplicate_groups",{**BASE,**args})["rowSets"]
    assert set(contracts["similar_partition_rows"])==set(rows[0])
    assert contracts["similar_review_summary"]["completed_texts"]["type"]=="integer"
    legacy = run(records,**args,duplicate_similar_budgeted=False)
    assert legacy["similar_review"]["status"] == "partial" and "similar_partition_rows" not in legacy
    assert "completed_texts" not in legacy["similar_review"] and "completed_texts" not in (
        describe("duplicate_groups",{**BASE,**args,similarity.BUDGETED:False})["rowSets"]["similar_review_summary"])


def test_thresholds_empty_input_and_partition_limits_are_not_zero():
    record = [row("0","aaaaaaaaaa"),row("0","aaaaaaaaab"),row("1","bbbbbbbbbb")]
    exact = run(record,similarity_threshold=.9)
    assert exact["similar_partition_rows"][0]["candidate_pairs"]==1
    strict = run(record,similarity_threshold=.9,duplicate_similar_method=similarity.ADJACENT,
                 duplicate_adjacent_min_chars=10,duplicate_adjacent_max_chars=10)
    assert strict["similar_partition_rows"][0]["status"]=="no_match"
    assert strict["similar_partition_rows"][0]["candidate_pairs"]==0
    assert strict["similar_partition_rows"][0]["max_similarity"] is None
    empty=run([])["similar_review"]
    assert empty["status"]=="empty" and empty["compared"]==empty["completed_texts"]==0
    for mode in ("representative",similarity.ADJACENT):
        exhausted = run([row("PRIVATE-GRID-854-A","synthetic"*8+str(i)) for i in range(8)]
                        +[row("PRIVATE-GRID-854-B","abcdefghijkl"),row("","SYNTHETIC_854_UNKNOWN")],
                        duplicate_similar_method=mode,duplicate_similar_work_limit=1000)
        assert exhausted["similar_dimension_rows"]==[] and exhausted["similar_review"]["status"]=="partial"
        assert exhausted["rowset_coverage"]["similar_partition_rows"]=="limited"
        status=exhausted["similar_review"]
        assert (status["compared"],status["completed_texts"],status["missing_key"])==(9,1,1)
        assert "PRIVATE-GRID-854-" not in str(exhausted) and "SYNTHETIC_854_UNKNOWN" not in str(exhausted)
        [loss,clean]=exhausted["similar_partition_rows"]
        assert (loss["grid"],clean["grid"])==("未公开组 001","未公开组 002")
        assert loss["status"]=="partial" and all(loss[k] is None for k in (*similarity.SUMMARY_COUNTS,"max_similarity"))
        assert clean["status"]=="no_match" and clean["candidate_pairs"]==0


def test_text_retention_cap_and_total_partition_guard_never_publish_full(monkeypatch):
    fixture = [row("zero","abcdef")] + [row("skew", "SYNTHETIC_BUDGET_" + "A"*400+str(i)) for i in range(190)]
    limited = run(fixture,duplicate_similar_text_kib=64)
    assert limited["similar_review"]["retained_text_bytes"] <= 64*1024
    assert limited["similar_review"]["comparison_omitted"] > 0
    assert limited["similar_review"]["status"]=="partial"
    assert limited["similar_dimension_rows"]==[]
    monkeypatch.setattr(similarity,"BUCKET_LIMIT",2)
    r=run([row("g"+str(i),"abcdefghijk") for i in range(3)])
    assert r["similar_review"]["unlocated_limit_rows"]==1
    assert r["similar_review"]["status"]=="partial" and r["similar_dimension_rows"]==[]
    assert len(r["similar_partition_rows"])==2
    assert r["similar_review"]["compared"]==r["similar_review"]["completed_texts"]==2

    # All three limits can coexist: no retained index for the fourth key,
    # only part of a skewed key retained, and one other key runs out of work.
    monkeypatch.setattr(similarity,"BUCKET_LIMIT",3)
    crowded = [row("work","x"*70+str(i)) for i in range(8)] + fixture + [row("unlocated","abcdefghijk")]
    combined = run(crowded, **{similarity.MEMORY:64, similarity.WORK:1000})
    assert combined["similar_review"]["unlocated_limit_rows"]==1
    assert combined["similar_review"]["comparison_omitted"]>1
    assert combined["similar_review"]["limited_partitions"]==2
    assert [r["status"] for r in combined["similar_partition_rows"]]==["partial","partial","no_match"]
    assert combined["similar_dimension_rows"]==[]


def test_raw_grid_reuse_gets_distinct_aliases_across_regions_and_months():
    raw = "PRIVATE-GRID-854-SHARED"
    records = [row(raw, body, region=province,month=month)
               for province,month in (("地区A","2026-02"),("地区A","2026-03"),("地区B","2026-02"))
               for body in ("synthetic-abc","synthetic-abd")]
    out = run(records,top_size=12)
    partitions=out["similar_partition_rows"]
    assert [(r["province"],r["month"],r["grid"],r["candidate_pairs"]) for r in partitions]==[
        ("地区A","2026-02","未公开组 001",1),("地区A","2026-03","未公开组 002",1),
        ("地区B","2026-02","未公开组 003",1)]
    assert [(r["province"],r["month"],r["grid"]) for r in out["similar_pair_samples"]]==[
        (r["province"],r["month"],r["grid"]) for r in partitions]
    assert raw not in str(out)
    legacy = run(records,top_size=12,duplicate_similar_budgeted=False)
    assert {r["grid"] for r in legacy["similar_pair_samples"]}=={raw}


def test_real_local_preview_save_formal_workbook_with_cross_page_pairs(tmp_path, monkeypatch):
    import csv
    import importlib
    import json
    import shutil
    from io import BytesIO
    from pathlib import Path
    from time import monotonic, sleep
    from urllib.parse import quote

    from fastapi.testclient import TestClient
    from openpyxl import load_workbook

    from terminator.analysis.portable import runtime
    from terminator.api.profiles_io import write_profile
    from terminator.config.profile import read_profile
    from terminator.data import dataset

    app = importlib.import_module("terminator.api.app")
    profile = tmp_path/"profiles"/"synthetic_854"
    template = Path(__file__).resolve().parents[1]/"profiles"/"monthly_similar_sample"
    shutil.copytree(template,profile)
    cfg = read_profile(str(profile))
    data = {**cfg["data"],"dataset_id":dataset.new_id(),
            "field_types":{**cfg["data"]["field_types"],"business_object":"keyword"},
            "required_fields":[*cfg["data"]["required_fields"],"business_object"]}
    old = {**cfg["metrics"]["metrics"][0],"duplicate_similar_evidence":False,"duplicate_similar_summary":True,
           "duplicate_similar_method":similarity.ADJACENT,"top_size":1,"similarity_threshold":.78}
    dims = ["province","grid","theme","month","status","group_count","candidate_pairs","max_similarity"]
    columns = [{"key":k,"label":k} for k in dims]
    sheet = {"sheet_name":"分区","rows":"similar_partition_rows","columns":columns,
             "strict_row_source":True,"limit_unbounded":True}
    report = {**cfg["report"],"outputs":{}}
    render = {"ledger_filename":"similar-854.xlsx","ledgers":{"coverage":{"metric":old["id"],"sheets":[sheet]}}}
    write_profile(profile,{"data":data,"metrics":{"metrics":[old]},"report":report,"render":render})

    rng = Random(8547)
    heavy = [row("PRIVATE-GRID-854-SKEW","MOCKTEXT854_"+"".join(rng.choices("abcd",k=7))) for _ in range(72)]
    records = heavy + [row("PRIVATE-GRID-854-PAIR","MOCKTEXT854_alpha"),row("PRIVATE-GRID-854-PAIR","MOCKTEXT854_alphb"),
                       row("PRIVATE-GRID-854-ZERO","MOCKTEXT854_solo"),row("", "MOCKTEXT854_unused"),heavy[0]]
    rng.shuffle(records)
    csv_path = tmp_path/"synthetic-854.csv"
    with csv_path.open("w",encoding="utf-8",newline="") as f:
        writer = csv.writer(f)
        writer.writerow(data["required_fields"])
        for n, r in enumerate(records):
            writer.writerow([f"PRIVATE-RECORD-854-{n}",r["period"],r["period"]+"-02",r["region"],r["entity_id"],r["topic"],r["content"],"合成业务"])
    assert dataset.import_local(profile,data,csv_path,replace=False,expected=0)["dataset"]["rowCount"]==len(records)
    known = displayed(oracle([r for r in records if r["entity_id"]],adjacent=True))
    # Keep the real DuckDB storage and its actual rows; use small transport pages to
    # force neighbouring text representatives to span shuffled input pages.
    original = runtime.record_pages
    pages = []
    def paged(*args):
        for page in original(*args):
            hits=page["hits"]["hits"]
            for n in range(0,len(hits),5):
                batch=hits[n:n+5]
                pages.append(len(batch))
                yield {"hits":{**page["hits"],"hits":batch}}
    monkeypatch.setattr(runtime,"record_pages",paged)
    monkeypatch.setattr(app,"PROFILES_DIR",profile.parent)
    monkeypatch.setattr(app,"REPO_ROOT",tmp_path)
    with TestClient(app.create_app()) as client:
        url = f"/api/profiles/{profile.name}/metrics"
        recv = client.post(url,json={"id":old["id"],"module":old["module"],"expected_metric":json.dumps(old),
                                     "params":{"duplicate_similar_budgeted":True}})
        assert recv.status_code==201,recv.text
        metric=read_profile(str(profile))["metrics"]["metrics"][0]
        trial=client.post("/api/metrics/preview",json={"profile":profile.name,"metric":metric})
        assert trial.status_code==200 and not trial.json()["mock"],trial.text
        result=trial.json()["data"]
        assert result["similar_review"]["status"]=="ok"
        assert result["similar_review"]["work_units"]>0
        assert result["similar_review"]["missing_key"]==result["similar_review"]["exact_copies"]==1
        assert len(pages)>1
        combined={**metric,"duplicate_theme_attribution":True,"object_field":"business_object",similarity.WORK:1000}
        overlap=client.post("/api/metrics/preview",json={"profile":profile.name,"metric":combined})
        assert overlap.status_code==200 and not overlap.json()["mock"],overlap.text
        check=overlap.json()["data"]
        assert check["similar_review"]["status"]=="partial"
        assert check["rowset_coverage"]=={"similar_partition_rows":"limited","similar_dimension_rows":"unavailable",
                                         "exact_attribution_rows":"complete","exact_attribution_groups":"complete",
                                         "similar_rows":"unavailable","similar_province_rows":"unavailable"}
        assert check["similar_dimension_rows"]==[] and check["exact_attribution_rows"]
        pages.clear()
        start=client.post("/api/reports/run",json={"profile":profile.name})
        assert start.status_code==200,start.text
        job=start.json()["jobId"]
        until=monotonic()+15
        while True:
            done=client.get("/api/reports/jobs/"+job).json()
            if done["status"] not in ("queued","running") or monotonic()>=until:
                break
            sleep(.04)
        assert done["status"]=="done",done
        [name]=[f["name"] for f in done["outputs"] if f["name"].endswith(".xlsx")]
        output=client.get(f"/api/reports/jobs/{job}/files/{quote(name)}")
        assert output.status_code==200,output.text[:300] if output.status_code != 200 else ""
    workbook=load_workbook(BytesIO(output.content),read_only=True,data_only=True)
    rows=list(workbook["分区"].values)
    header=next(i for i,r in enumerate(rows) if r[:len(dims)]==tuple(dims))
    values={(r[0],r[1],r[2],r[3]):r[4:] for r in rows[header+1:] if r[0]}
    assert set(known)==set(values)
    for keys, counts in known.items():
        status, groups, pairs, maximum = values[keys]
        assert (status,groups,pairs)==("ok" if counts[3] else "no_match",counts[0],counts[3])
        if counts[4] is None:
            assert maximum in (None,"—")
        else:
            assert maximum == pytest.approx(counts[4])
    all_cells=str([list(s.values) for s in workbook.worksheets])
    visible_similarity={k:v for k,v in result.items() if k.startswith("similar_")}
    for product in (all_cells,str(visible_similarity)):
        assert all(value not in product for value in ("MOCKTEXT854","PRIVATE-RECORD-854","PRIVATE-GRID-854-"))
    workbook.close()
    print(f"True DuckDB/HTTP report {job}: {len(records)} facts, {len(pages)} small actual batches, "
          f"work {result['similar_review']['work_units']}, XLSX {len(output.content)} bytes")


def test_local_positioning_with_representatives_keeps_the_old_first_match_order():
    from types import SimpleNamespace

    def collect(budgeted):
        params = {**BASE,similarity.SUMMARY:False,similarity.MODE:True,similarity.BUDGETED:budgeted,
                  "similarity_threshold":.5,"top_size":3}
        pol = ExactPolicy.parse(params)
        snap = SimpleNamespace(version=1,schema=FIELDS)
        rules = similarity.Rules.parse(params,pol,{"engine":"duckdb","field_types":FIELDS})
        review = similarity.Review(rules,snap,2)
        for n,content in enumerate(("aabb","aaaa","bbbb"),1):
            review.add({"_source_row":n},row("G",content))
        return review.finish(_cluster_candidates)

    old,new=collect(False),collect(True)
    assert old["similar_review"]["candidate_pairs"]==new["similar_review"]["candidate_pairs"]==2
    assert old["similar_evidence_rows"]==new["similar_evidence_rows"]
    assert {r["grid"] for r in new["similar_evidence_rows"]}=={"G"}
    assert {r["grid"] for r in new["similar_partition_rows"]}=={"未公开组 001"}


@pytest.mark.parametrize("adjacent",[True,False])
def test_spill_matches_independent_groups_and_updates_cross_page_neighbours(adjacent):
    texts = [row("01", s, region="X") for s in
             ("aaaaaaaabb","aaaaaaaaaa","aaaaaaaaab","aaaaaaaaab")]
    texts += [row("02", s, region="X") for s in ("aaaaaaaaaa","aaaaaaaabb")]
    texts += [row("01", s, region="Y") for s in ("aaaaaaaaaa","aaaaaaaaab")]
    opts={similarity.SPILL:True, similarity.MEMORY:64, "similarity_threshold":.8}
    if adjacent:
        opts.update({similarity.METHOD:similarity.ADJACENT,similarity.MIN_LENGTH:10,similarity.MAX_LENGTH:20})
    for records in (texts, list(reversed(texts))+[row("02","aaaaaaaaab",region="X")]):
        expect=displayed(oracle(records,adjacent=adjacent,threshold=.8))
        a=run(records,**opts)
        b=run(list(reversed(records)),**opts,top_size=3)
        assert a["similar_partition_rows"]==b["similar_partition_rows"]
        assert a["similar_dimension_rows"]==b["similar_dimension_rows"]
        actual={tuple(r[k] for k in similarity.GROUP):tuple(r[k] for k in (*similarity.SUMMARY_COUNTS,"max_similarity"))
                for r in a["similar_partition_rows"]}
        assert actual==expect
        assert a["similar_review"]["spool_cache_bytes"]==65536
        assert a["similar_review"]["spool_disk_bytes"]>0
        if adjacent:
            assert [r["candidate_pairs"] for r in a["similar_dimension_rows"]]==([2,1] if records is texts else [4,1])
        else:
            assert a["similar_partition_rows"][1]["candidate_pairs"]>=1  # >= boundary


def test_spill_work_exhaustion_distinguishes_zero_unknown_and_unlocated_input():
    rows=[row("001", "aaaaaaaaaaa"+str(i)) for i in range(10)]
    rows += [row("002","aaaaaaaaaaaa"), row("","unknownxxxx")]
    opts = {similarity.SPILL:True,similarity.METHOD:similarity.ADJACENT,
            similarity.WORK:1000,similarity.MEMORY:64}
    result=run(rows,**opts)
    [partial, zero]=result["similar_partition_rows"]
    assert all(partial[k] is None for k in (*similarity.SUMMARY_COUNTS,"max_similarity"))
    assert (partial["status"],zero["status"],zero["candidate_pairs"],zero["max_similarity"])==("partial","no_match",0,None)
    assert result["similar_dimension_rows"]==[]
    total=result["similar_review"]
    assert (total["missing_key"],total["completed_texts"],total["uncomputed_texts"])==(1,1,10)
    assert total["work_units"] <= 1000


def test_spill_completes_single_partition_above_old_maximum_work():
    # Distinct Han characters repeated 80 times are a known zero-similarity
    # independent oracle, while every prior representative must be checked.
    size, length = 1200, 80
    records = [row("skew", chr(0x4E00 + i) * length) for i in range(size)]
    work = size * (size - 1) // 2 * (1 + 2 * length)
    old = run(records, **{similarity.MEMORY: 32768, similarity.WORK: 100_000_000})
    assert old["similar_review"]["status"] == "partial"
    assert old["similar_review"]["compared"] == size and old["similar_review"]["comparison_omitted"] == 0
    assert not old["similar_dimension_rows"]
    result = run(records, **{similarity.SPILL: True, similarity.MEMORY: 64, similarity.WORK: work})
    [partition] = result["similar_partition_rows"]
    assert result["similar_review"]["status"] == "ok"
    assert result["similar_review"]["work_units"] == work > 100_000_000
    assert result["similar_review"]["completed_texts"] == size
    assert result["similar_review"]["spool_disk_bytes"] > result["similar_review"]["spool_cache_bytes"]
    assert tuple(partition[k] for k in ("status", *similarity.SUMMARY_COUNTS, "max_similarity")) == (
        "no_match", 0, 0, 0, 0, None,
    )


def test_mode_switch_preflight_finds_routed_sheet_and_action_plan_fields():
    from terminator.api.metric_check import _referenced_metrics

    sid = "s"
    cfg = {"report": {"chapters": [{"id": "a", "title": "A", "sections": [{
        "id": sid, "title": "S", "metrics": ["duplicate", "action"],
    }]}]}, "metrics": {"metrics": [
        {"id": "duplicate", "module": "duplicate_groups", similarity.SUMMARY: True},
        {"id": "action", "module": "action_plan", "inputs": {"evidence": "duplicate"}, "rows": [
            {"source": "evidence", "cells": {"prior": "{semantic_covered}", "actual": "{group_count}"}},
        ]},
    ]}, "render": {"content_templates": {"sections": {sid: {"blocks": [{
        "type": "table", "ledger_only": True, "ledger_sheet": "路由表", "metric": "duplicate",
        "rows": "all_theme_rows", "columns": [{"key": "meaning"}, {"key": "theme"}],
    }]}}}}}
    invalid = []
    _referenced_metrics(cfg, invalid=invalid)
    assert len(invalid) == 2
    assert any("路由表" in f["where"][0] and "all_theme_rows.meaning" in f["message"] for f in invalid)
    assert any("行动列「prior」" in f["where"][0] and "semantic_covered" in f["message"] for f in invalid)
    cfg["metrics"]["metrics"][0][similarity.SUMMARY] = False
    invalid.clear()
    _referenced_metrics(cfg, invalid=invalid)
    assert not invalid


def test_reopened_similarity_formal_saved_scope_and_cancellation(tmp_path, monkeypatch):
    """New regressions only: saved mode incompatibility and a larger disk run."""
    import csv
    import importlib
    import json
    import shutil
    from concurrent.futures import ThreadPoolExecutor
    from io import BytesIO
    from pathlib import Path
    from threading import Event
    from time import monotonic, sleep
    from urllib.parse import quote

    from fastapi.testclient import TestClient
    from openpyxl import load_workbook

    from terminator.analysis.portable import runtime
    from terminator.api.profiles_io import write_profile
    from terminator.config.profile import read_profile
    from terminator.data import dataset
    from terminator.data.revisions import storage

    api=importlib.import_module("terminator.api.app")
    profile=tmp_path/"profiles"/"synthetic_spill_854"
    template=Path(__file__).resolve().parents[1]/"profiles"/"monthly_similar_sample"
    shutil.copytree(template,profile)
    cfg=read_profile(str(profile))
    data={**cfg["data"],"dataset_id":dataset.new_id(),"theme_meanings":{"合成主题":"独立释义"}}
    legacy={**cfg["metrics"]["metrics"][0],similarity.MODE:False}
    formula={"id":"old_ratio","module":"metric_formula","inputs":{"n":legacy["id"]},
             "formula_bindings":["n=semantic_group_count"],"formula_expression":"n * 2"}
    report={**cfg["report"],"outputs":{"markdown":[{"filename":"test.md","key":"md"}]}}
    report["chapters"][0]["sections"][0]["metrics"].append(formula["id"])
    def sheet(title,rows,fields):
        return {"sheet_name":title,"rows":rows,"strict_row_source":True,"limit_unbounded":True,
                "columns":[{"key":k,"label":k} for k in fields]}
    render={"ledger_filename":"spill-854.xlsx","ledgers":{
        "legacy":{"metric":legacy["id"],"sheets":[sheet("旧主题","all_theme_rows",("theme","meaning"))]},
        "formula":{"metric":formula["id"],"sheets":[sheet("旧公式","rows",("shown",))]},
    },"content_templates":{"sections":{"candidate_review":{"blocks":[
        {"type":"text","text":"语义合成组 {similar_audit::semantic_group_count:int}"},
    ]}}}}
    write_profile(profile,{"data":data,"metrics":{"metrics":[legacy,formula]},"report":report,"render":render})

    def publish(name, records, offset=0):
        path=tmp_path/name
        with path.open("w",encoding="utf-8",newline="") as f:
            w=csv.writer(f)
            w.writerow(data["required_fields"])
            for i,r in enumerate(records,offset):
                w.writerow((f"ROW-ONLY-{i}",r["period"],r["period"]+"-02",r["region"],
                            r["entity_id"],r["topic"],r["content"]))
        return dataset.import_local(profile,data,path,replace=False,expected=int(bool(offset)))["dataset"]["rowCount"]

    initial=[row("grid-old","SYNTHETIC-NOTE-OLD")]*2
    assert publish("old.csv",initial)==2
    rng=Random(854)
    more=[row(f"grid-private-{i:05d}","aaaaaaaaaa",region="Small") for i in range(20_003)]
    more += [row("zz-skew",("x"*68)+f"{i:04}",region="Skew") for i in range(420)]
    more += [row("dup-heavy","event-copy-only",region="Repeat")]*200
    more += [row("", "synthetic-missing", region="Missing")]
    rng.shuffle(more)
    records=initial+more

    sample_plan={similarity.SUMMARY:True,similarity.BUDGETED:True,similarity.SPILL:True,similarity.MEMORY:64,
                 similarity.METHOD:similarity.ADJACENT,similarity.MIN_LENGTH:10,similarity.MAX_LENGTH:90,
                 similarity.WORK:5_000_000,"similarity_threshold":.8,"top_size":1}
    scratch=storage(profile)/"similar-scratch"
    expected=displayed(oracle([r for r in records if r["entity_id"]],adjacent=True,threshold=.8))
    orig_pages=runtime.record_pages
    pages=[]
    def read_pages(*args):
        for page in orig_pages(*args):
            pages.append(len(page["hits"]["hits"]))
            yield page
    monkeypatch.setattr(runtime,"record_pages",read_pages)
    monkeypatch.setattr(api,"PROFILES_DIR",profile.parent)
    monkeypatch.setattr(api,"REPO_ROOT",tmp_path)
    monkeypatch.setattr(api,"_jobs",{})

    def preflight(client):
        return client.get(f"/api/profiles/{profile.name}/metric-check").raise_for_status().json()

    def save(client, metric, params, *, remove=()):
        last=next((a for a in read_profile(str(profile))["metrics"]["metrics"] if a["id"]==metric["id"]),None)
        args={"id":metric["id"],"module":metric["module"],"params":params}
        if last:
            args.update(expected_metric=json.dumps(last),remove_params=list(remove))
        reply=client.post(f"/api/profiles/{profile.name}/metrics",json=args)
        assert reply.status_code==201, reply.text
        return next(a for a in read_profile(str(profile))["metrics"]["metrics"] if a["id"]==metric["id"])

    def formal(client, *, failure=False):
        first=client.post("/api/reports/run",json={"profile":profile.name}).raise_for_status().json()["jobId"]
        until=monotonic()+35
        while monotonic()<until:
            done=client.get(f"/api/reports/jobs/{first}").raise_for_status().json()
            if done["status"] not in {"queued","running"}:
                break
            sleep(.06)
        if failure:
            assert done["status"]=="error" and not done["outputs"] and any("配置预检" in line for line in done["logs"]),done
            return first,None
        assert done["status"]=="done",done
        target=next(o["name"] for o in done["outputs"] if o["name"].endswith(".xlsx"))
        result=client.get(f"/api/reports/jobs/{first}/files/{quote(target)}")
        assert result.status_code==200,result.text[:200] if not result.is_success else ""
        return first,load_workbook(BytesIO(result.content),read_only=True,data_only=True)

    with TestClient(api.create_app()) as client:
        assert preflight(client)["status"]=="passed"
        oldjob, oldbook=formal(client)
        assert ("合成主题","独立释义") in list(oldbook["旧主题"].values)
        assert (2,) in list(oldbook["旧公式"].values)
        oldbook.close()
        switched=save(client,legacy,sample_plan)
        bad=preflight(client)
        assert bad["status"]=="blocked"
        refs=[(f["message"],f["where"][0],f["fix"]) for f in bad["findings"] if f["kind"]=="duplicate_mode_binding"]
        assert any("all_theme_rows.meaning" in field and "旧主题" in loc for field,loc,_ in refs)
        assert any("semantic_group_count" in field and "正文" in loc for field,loc,_ in refs)
        assert any("semantic_group_count" in field and "old_ratio" in loc for field,loc,_ in refs)
        assert all("保留" in fix for _,_,fix in refs)
        blocked,_=formal(client,failure=True)
        tiny=client.post("/api/metrics/preview",json={"profile":profile.name,"metric":switched}).raise_for_status().json()["data"]
        assert tiny["semantic_group_count"] is None and tiny["semantic_covered"] is None
        assert tiny["all_theme_rows"][0]["meaning"] is None
        assert tiny["similar_review"]["candidate_pairs"]==0  # ran to completion with no candidate
        assert tiny["similar_partition_rows"][0]["status"]=="no_match"
        restored=save(client,legacy,{similarity.MODE:False},remove=sample_plan)
        assert preflight(client)["status"]=="passed"
        original=client.post("/api/metrics/preview",json={"profile":profile.name,"metric":restored}).raise_for_status().json()["data"]
        assert original["semantic_group_count"]==1 and original["all_theme_rows"][0]["meaning"]=="独立释义"

        fresh={**legacy,"id":"disk_audit"}
        fresh=save(client,fresh,{**{k:v for k,v in fresh.items() if k not in {"id","module"}},**sample_plan})
        assert publish("larger.csv",more,offset=2)==len(records)
        ledgers=read_profile(str(profile))["render"]["ledgers"]
        ledgers["new"]={"metric":"disk_audit","sheets":[
            sheet("完整地区","similar_dimension_rows",(*similarity.SUMMARY_KEYS,*similarity.SUMMARY_COUNTS,"max_similarity")),
            sheet("落盘收据","similar_review_summary",("status","observed","compared","exact_copies","completed_texts",
                                                      "work_units","spool_disk_bytes","spool_cache_bytes")),
        ]}
        saved=client.put(f"/api/profiles/{profile.name}/ledgers",json={"ledgers":ledgers,"replace":True})
        assert saved.is_success,saved.text
        assert preflight(client)["status"]=="passed"
        # Full legacy allocation still cannot retain >20,000 partitions.
        old_memory=client.post("/api/metrics/preview",json={"profile":profile.name,"metric":{
            **fresh,similarity.SPILL:False,similarity.MEMORY:32768}}).raise_for_status().json()["data"]
        assert old_memory["similar_review"]["status"]=="partial" and old_memory["similar_review"]["unlocated_limit_rows"]==6
        assert len(old_memory["similar_partition_rows"])==20_000
        assert old_memory["similar_review"]["retained_text_bytes"] < 32*1024**2
        assert not old_memory["similar_dimension_rows"]

        disk_results = []
        original_output = similarity.Review._output
        def capture(review, *args, **kwargs):
            result = original_output(review, *args, **kwargs)
            if review.spool is not None:
                disk_results.append(result)
            return result
        monkeypatch.setattr(similarity.Review,"_output",capture)
        pages.clear()
        start=monotonic()
        job,book=formal(client)
        elapsed=monotonic()-start
        assert len(pages)>1
        [disk_result] = disk_results
        by_partition = {tuple(r[k] for k in similarity.GROUP):tuple(r[k] for k in (*similarity.SUMMARY_COUNTS,"max_similarity"))
                        for r in disk_result["similar_partition_rows"]}
        assert by_partition == expected
        assert disk_result["similar_review"]["missing_key"] == 1
        assert disk_result["similar_review"]["uncomputed_texts"] == 0
        assert all(secret not in str(disk_result) for secret in ("ROW-ONLY-", "event-copy-only", "grid-private-"))
        actual={tuple(r[:3]):r[3:] for r in list(book["完整地区"].values)[1:]}
        totals=defaultdict(list)
        for (region,_,theme,month), counts in expected.items():
            totals[region,theme,month].append(counts)
        want={k:(*(sum(row[i] for row in counts) for i in range(4)),
                 max((row[4] for row in counts if row[4] is not None),default=None)) for k,counts in totals.items()}
        assert set(actual)==set(want)
        for k,expect in want.items():
            assert actual[k][:4]==expect[:4]
            assert actual[k][4]==(None if expect[4] is None else pytest.approx(expect[4]))
        receipt=list(book["落盘收据"].values)[1]
        assert receipt[:5]==("ok",len(records),20_425,200,20_425)
        assert receipt[5] <= sample_plan[similarity.WORK] and receipt[6]>65536 and receipt[7]==65536
        book.close()
        assert scratch.is_dir() and not list(scratch.iterdir())

        # Hold an actual scanned skew partition until cancellation is received.
        reached=Event()
        release=Event()
        compare=similarity.Review._spilled_partition
        def hold(review,key,limit):
            if key[1]=="zz-skew":
                reached.set()
                assert release.wait(8)
            return compare(review,key,limit)
        monkeypatch.setattr(similarity.Review,"_spilled_partition",hold)
        headers={"X-DAT-Preview-Key":"f"*32}
        with ThreadPoolExecutor(max_workers=1) as pool:
            future=pool.submit(client.post,"/api/metrics/preview",json={"profile":profile.name,"metric":fresh},headers=headers)
            try:
                assert reached.wait(15)
                sleep(1.05)  # next bounded comparison progress is not throttled away
                stopped=client.delete("/api/metrics/preview",params={"profile":profile.name},headers=headers)
                assert stopped.status_code==200 and stopped.json() is True
            finally:
                release.set()
            result=future.result(timeout=15)
        assert result.status_code==409 and "已取消" in result.text
        assert not list(scratch.iterdir())
    print(f"DuckDB disk formal {job}: {len(records)} rows, {len(expected)} partitions, "
          f"{receipt[2]} distinct texts, {receipt[5]} work units, {receipt[6]} disk bytes, "
          f"{receipt[7]} SQLite cache bytes, {elapsed:.3f}s; legacy {oldjob}, blocked {blocked}, real trial cancelled")
