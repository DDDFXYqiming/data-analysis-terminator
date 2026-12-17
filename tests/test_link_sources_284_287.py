from decimal import Decimal

import pytest

from terminator.analysis.metrics.execution import execute_metrics
from terminator.data import dataset
from terminator.data.link_sources import (
    auxiliary_current, csv_rows, inventories, key_audit, publish_auxiliary, snapshot_rows,
)

HEAD="编号,区域\n"


def setup(tmp_path,name="alpha"):
    profile=tmp_path/"profiles"/name
    profile.mkdir(parents=True)
    data=dict(engine="duckdb",dataset_id=dataset.new_id(),
              field_types={"shop":"keyword","amount":"float","private":"keyword"},adapter="field_pool")
    return profile,data


def commit_main(profile,data,rows):
    return dataset.publish_rows(profile,data,data["field_types"],lambda:(len(rows),iter(rows)),replace=True,expected=0)


def csv(raw):
    return raw.encode("utf-8")


def test_dictionary_has_independent_identity_versions_and_failed_replace_keeps_last(tmp_path):
    profile,data=setup(tmp_path)
    commit_main(profile,data,[{"shop":"01","amount":1,"private":"yes"}])
    first=publish_auxiliary(profile,data,csv(HEAD+"01,东\n03,西\n"),0)
    assert first["rowCount"]==2 and first["version"]==1
    second=publish_auxiliary(profile,data,csv(HEAD+"01,东\n03,西\n04,南\n05,北\n"),1)
    assert second["version"]==2 and second["rowCount"]==4
    assert dataset.current(profile,data).version==1
    with pytest.raises(ValueError,match="缺少已有列"):
        publish_auxiliary(profile,data,csv("编号\n01\n"),2)
    with pytest.raises(ValueError,match="变更"):
        publish_auxiliary(profile,data,csv(HEAD+"01,东\n"),1)
    assert auxiliary_current(profile,data).info()==second
    clone=profile.parent/"same_display_other_profile"
    clone.mkdir()
    # Even when a copied profile references the exact same primary dataset, no dictionary is shared.
    assert inventories(clone,data)["auxiliary"]["version"]==0
    assert inventories(clone,data)["auxiliary"]["datasetId"]!=second["datasetId"]


def test_key_preflight_keeps_zeroes_and_sees_cross_page_duplicates():
    header, rows=csv_rows(csv("区,号\n东,01\n东,01\n西,01\n西,\n"))
    assert header==["区","号"] and rows[0]["号"]=="01"
    a,*_=key_audit(enumerate(rows,2),["区","号"],"CSV")
    assert [a[x] for x in ("completeRows","missingRows","duplicateGroups","duplicateRows")]==[3,1,1,2]
    a,*_=key_audit(enumerate(rows,2),["号"],"CSV")
    assert a["duplicateRows"]==3
    long=iter([(2,{"编号":"00001"})]+[(i+3,{"编号":str(i)}) for i in range(5000)]+[(5003,{"编号":"00001"})])
    a,samples,_=key_audit(long,["编号"],"CSV")
    assert a["completeRows"]==5002 and a["duplicateGroups"]==1 and samples[0]["positions"]=="2、5003"


def test_actual_duckdb_link_preserves_scope_and_can_reconcile_inner_exclusions(tmp_path):
    profile,data=setup(tmp_path)
    commit_main(profile,data,[{"shop":"A","amount":Decimal(n),"private":"allowed"} for n in (10,20)]
                +[{"shop":"B","amount":5,"private":"allowed"},{"shop":None,"amount":0,"private":"allowed"},
                  {"shop":"X","amount":999,"private":"restricted"}])
    publish_auxiliary(profile,data,csv(HEAD+"A,东\nC,西\n"),0)
    def ctx():
        return {"profile_path":str(profile),"data_profile":{**data,"row_filters":[dict(field="private",op="eq",value="allowed")]}}
    cfg=dict(id="l",module="lookup_reconcile",lookup_left_keys=["shop"],lookup_right_keys=["编号"],
             lookup_columns=["区域"],lookup_group_column="区域",lookup_amount_field="amount",lookup_limit=1)
    one=execute_metrics(None,("l",),[cfg],ctx())["l"]
    assert [one[k] for k in ("mainRows","matchingRows","matchingPct","emptyKeys","orphanRows","unusedDictionaryKeys","resultRows","resultAmount")]==[4,2,50,1,1,1,4,35]
    assert one["groupRows"][0]=={"group":"东","rows":2,"amount":30}
    assert len(one["rows"])==1 and "rows" in one["truncatedRowSets"]
    assert [(x["category"],x["key"],x["affected"]) for x in one["auditRows"]]==[
        ("主表孤立键","B",1),("空键",None,1),("未使用字典键","C",1)]
    inner=execute_metrics(None,("l",),[dict(cfg,lookup_mode="inner")],ctx())["l"]
    assert inner["resultRows"]==2 and inner["resultAmount"]==30 and inner["auditRows"]==one["auditRows"]
    publish_auxiliary(profile,data,csv(HEAD+"A,东\nC,西\nA,南\n"),1)
    bad=execute_metrics(None,("l",),[cfg],ctx())["l"]
    assert bad["status"]=="right_conflict" and bad["auditRows"][0]["key"]=="A" and not bad["rows"]
    publish_auxiliary(profile,data,csv(HEAD+"A,东\nB,东\nC,西\n"),2)
    after=execute_metrics(None,("l",),[cfg],ctx())["l"]
    assert after["matchingRows"]==3 and after["mainVersion"]==1 and after["auxiliaryVersion"]==3
    assert {r["category"] for r in after["auditRows"]}=={"空键","未使用字典键"}
    with pytest.raises(RuntimeError,match="不兼容"):
        execute_metrics(None,("l",),[dict(cfg,lookup_left_keys=["amount"])],ctx())

def test_snapshot_scan_detects_duplicate_beyond_first_duckdb_fetch_page(tmp_path):
    profile, data = setup(tmp_path)
    raw = HEAD + "00001,东\n" + "".join(f"{i},西\n" for i in range(4200)) + "00001,南\n,\n"
    publish_auxiliary(profile, data, csv(raw), 0)
    stored = auxiliary_current(profile, data)
    stats, samples, _ = key_audit(snapshot_rows(stored, ["编号"]), ["编号"], "存量", stored.version)
    assert (stats["completeRows"], stats["duplicateRows"], stats["missingRows"]) == (4202, 2, 1)
    assert samples[0]["positions"] == "1、4202"
