from contextlib import closing

import pytest

from tests.test_business_rules_384 import CONTRACT, METRIC, profile
from terminator.analysis.portable.definition import AnalysisSpec
from terminator.analysis.portable.duckdb import execute
from terminator.analysis.portable.query import bind
from terminator.business_rule_subtable import SampleBlock, picked_sample
from terminator.business_rules import Contract, RuleError, operating_day_basis
from terminator.data import dataset

pytest.importorskip("duckdb")


def evaluate(tmp_path,missing=False):
    p,data,_=profile(tmp_path,"sample_scope",missing=missing)
    snap=dataset.current(p,data)
    query=bind(AnalysisSpec.model_validate({k:v for k,v in METRIC.items() if k not in {"module","id"}}),{"data_profile":data})
    target=SampleBlock(section="rank",block_id="explicit-orders-subtable",metric="shops",shop_key_field="store")
    contract=Contract(**CONTRACT)
    calls=[]
    def for_table(other=None,days=30,trust=None):
        with closing(dataset.connect(snap.path)) as conn:
            def scoped(q,m):
                calls.append(q.where)
                return execute(q,m,snap,connection=conn)
            return picked_sample(target,other or target,trustworthy_shop_keys={"store"} if trust is None else trust,
                                 contract=contract,query=query,execute=scoped,threshold=days,units=operating_day_basis(p,data))
    return target,query,calls,for_table


def test_only_the_explicit_subtable_excludes_known_new_shop_in_actual_duckdb(tmp_path):
    target,query,calls,run=evaluate(tmp_path)
    assert run(target.model_copy(update={"block_id":"other-table"})) is None and calls==[]
    result=run()
    assert result["total_orders"]==10000 and result["subtable_orders"]==7740 and result["excluded_shops"]==1
    assert [r["store"] for r in result["rows"]]==["松桥","东港","青岚"]
    assert calls[2][:-1]==query.where and calls[2][-1].field=="store"
    assert set(calls[2][-1].values)=={"松桥","东港","青岚"}
    assert run(days=18)["subtable_orders"]==10000
    with pytest.raises(RuleError,match="稳定门店键"):run(trust=set())


def test_missing_days_do_not_drop_orders_from_subtable(tmp_path):
    _,_,_,run=evaluate(tmp_path,missing=True)
    result=run()
    assert result["total_orders"]==result["subtable_orders"]==10000
    assert result["unverified_shop_keys"]==("海岸",) and result["excluded_shops"]==0


def test_sample_receipt_is_bound_to_current_registered_block_and_operator_key(tmp_path):
    import json
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from terminator.api.business_rule_routes import business_rule_routes
    from terminator.business_rule_subtable import registered_blocks
    from terminator.business_rules import rule_revision
    from terminator.config.profile import read_profile

    p,_,_=profile(tmp_path,"sample_plan",declare=True)
    policy=tmp_path/"data"
    policy.mkdir(exist_ok=True)
    key_file=policy/"business_rule_shop_keys.json"
    cfg=p/"render.json"
    render=json.loads(cfg.read_text())
    blocks=render["content_templates"]["sections"]["rank"]["blocks"]
    original={**blocks[0]}
    blocks[0]["business_sample_id"]="sample_primary"
    blocks.append({**original,"business_sample_id":"sample_comparison"})
    def save():
        cfg.write_text(json.dumps(render),encoding="utf-8")
    save()
    app=FastAPI(); app.include_router(business_rule_routes(tmp_path/"profiles",policy))
    http=TestClient(app)
    base="/api/business-rules/sample_plan"
    assert http.get(base+"/sample/targets").json()["targets"]==[]
    key_file.write_text('{"sample_plan":["store"]}',encoding="utf-8")
    selected,comparison=[x["target"] for x in http.get(base+"/sample/targets").json()["targets"]]
    def preview(scope="profile"):
        return http.post(base+"/sample/preview",json={"target":selected,"mutation":{"action":"apply",
            "decision":{"scope":scope,"threshold":30,"targets":["sample_plan"]}}})
    assert preview("general").status_code==422
    previewed=preview()
    assert previewed.is_success,previewed.text
    ticket=previewed.json()
    assert ticket["before"]["subtable_orders"]==10000
    assert ticket["after"]==dict(subtable_orders=7740,total_orders=10000,excluded_shops=1,unverified=0)
    assert http.post(base+"/sample/confirm",json={"target":comparison,"token":ticket["token"]}).status_code==409
    assert http.post(base+"/confirm",json={"contract":CONTRACT,"token":ticket["token"]}).status_code==409
    assert http.post(base+"/sample/status",json={"target":selected}).json()["history"]==[]
    assert http.post(base+"/sample/confirm",json={"target":selected,"token":ticket["token"]}).json()["version"]==1
    assert http.post(base+"/sample/confirm",json={"target":selected,"token":ticket["token"]}).json()["version"]==1
    assert http.post(base+"/sample/status",json={"target":comparison}).json()["active"] is None
    old=rule_revision(p)
    # Copying an ID disqualifies both occurrences, regardless of their positions.
    blocks[1]["business_sample_id"]="sample_primary"
    save()
    assert not registered_blocks(read_profile(str(p)))
    assert http.post(base+"/sample/confirm",json={"target":selected,"token":ticket["token"]}).status_code==409
    # With a live registration, operator revocation still fails closed and expires the cache signature.
    blocks[1]["business_sample_id"]="sample_comparison"
    save()
    key_file.unlink()
    assert rule_revision(p)!=old
    assert http.post(base+"/sample/confirm",json={"target":selected,"token":ticket["token"]}).status_code==409
