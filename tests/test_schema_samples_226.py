from copy import deepcopy
import socket

from terminator.api.mock_data import profile_metrics
from terminator.api.schema_samples import _build_cached


def profile():
    return {
        "data": {"field_types":{"place":"keyword","type":"keyword","sum_val":"float","t":"date","m":"integer"},
                 "field_aliases":{"园区":"place","品类":"type"},"date_field":"t","month_field":"m","target_month":"202612"},
        "metrics":{"metrics":[
            {"id":"sample_count","module":"count_total"},
            {"id":"sample_sites","module":"terms_distribution","field":"place"},
            {"id":"sample_nested","module":"terms_nested","field":"place","sub_agg":{"type":"terms","field":"type"},"sub_agg_name":"categories"},
            {"id":"sample_days","module":"date_histogram","field":"t","calendar_interval":"day"},
            {"id":"sample_values","module":"stats_range","field":"sum_val","ranges":[{"from":0,"to":15},{"from":15,"to":100}]},
            {"id":"sample_two_month","module":"aggregate","scope":"all","dimensions":[{"key":"month","field":"t","grain":"month"}],
             "measures":[{"key":"qty","op":"count"},{"key":"revenue","op":"sum","field":"sum_val","unit":"元"}]},
            {"id":"sample_projection","module":"result_projection","inputs":{"source":"sample_sites"},
             "row_set":"items","key_column":"key","value_column":"count"},
            {"id":"bad_shape","module":"aggregate","measures":[{"key":"missing","op":"sum","field":"nonexistent"}]},
            {"id":"unknown","module":"not_in_the_registry"},
        ]},
    }


def test_synthetic_values_share_schema_and_period(monkeypatch):
    def offline(*args,**kwargs):
        raise AssertionError("sample generator opened a network connection")
    monkeypatch.setattr(socket,"create_connection",offline)
    _build_cached.cache_clear()
    cfg=profile()
    first=profile_metrics(cfg)
    total=first["sample_count"]["total"]
    assert total==12
    terms=deepcopy(first["sample_sites"]["items"])
    assert sum(b["count"] for b in terms)==total
    assert abs(sum(b["share_pct"] for b in terms)-100)<.03
    assert all(b["key"].startswith("园区示例") for b in terms)
    nested=first["sample_nested"]["items"]
    assert nested and sum(row["count"] for row in nested)==total
    assert all(sum(x["count"] for x in r["categories"])==r["count"] for r in nested)
    assert all(x["key"].startswith("品类示例") for r in nested for x in r["categories"])
    assert len(first["sample_days"]["points"])==12
    assert all(b["key"].startswith("2026-12") for b in first["sample_days"]["points"])
    values=first["sample_values"]
    assert sum(b["doc_count"] for b in values["buckets"])==total
    assert values["stats"]["avg"]*total==values["stats"]["sum"]
    portable=first["sample_two_month"]
    assert [r["month"] for r in portable["items"]]==["2026-11","2026-12"]
    assert portable["items"][1]["qty"]==total and portable["items"][1]["revenue"]==values["stats"]["sum"]
    assert portable["engine"]=="sample" and portable["version"] is None and "datasetId" not in portable
    assert sum(p["value"] for p in first["sample_projection"]["rows"])==total
    assert first["bad_shape"]["items"]==first["unknown"]["items"]==[]
    cache_before=_build_cached.cache_info()
    first["sample_sites"]["items"].pop()
    assert profile_metrics(cfg)["sample_sites"]["items"]==terms
    assert _build_cached.cache_info().hits==cache_before.hits+1
    other=deepcopy(cfg)
    other["data"]["field_aliases"]={"分馆":"place","种类":"type"}
    other["data"]["target_month"]="202701"
    viewed=profile_metrics(other)
    assert all(b["key"].startswith("分馆示例") for b in viewed["sample_sites"]["items"])
    assert all(b["key"].startswith("2027-01") for b in viewed["sample_days"]["points"])
    assert "园区" not in repr(viewed)


def test_sample_cap_preserves_custom_identity_and_reuses_same_dataset():
    cfg=profile()
    cfg["metrics"]["metrics"]=[{"id":f"dynamic_{i}","module":"count_total"} for i in range(102)]
    cfg["metrics"]["metrics"].append({"id":"lib_total","module":"count_total"})
    result=profile_metrics(cfg,profile_name="my_custom_library")
    assert len(result)==103 and {x["total"] for x in result.values()}=={12}
    original=profile_metrics(cfg,profile_name="mock_library")
    assert original["lib_total"]["total"]==199970
    assert original["dynamic_99"]["total"]==12
