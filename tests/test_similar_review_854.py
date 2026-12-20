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
    for start in range(0, len(records), 7):
        for source in records[start:start+7]:
            collector.add({}, source)
    return collector.finish(_cluster_candidates)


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
                                         "exact_attribution_rows":"complete","exact_attribution_groups":"complete"}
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
