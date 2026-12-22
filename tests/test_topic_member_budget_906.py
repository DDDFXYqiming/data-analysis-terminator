from __future__ import annotations

import importlib
import os
from pathlib import Path
import shutil
from threading import Event
from time import monotonic, sleep

from fastapi.testclient import TestClient
import pytest

from terminator.analysis.metrics.execution import reusable_result
from terminator.analysis.metrics.standalone import topic_text_review as tr
from terminator.analysis.metrics.standalone.topic_facts import Module
from terminator.config.profile import read_profile
from terminator.config.schema import MetricDefinition
from terminator.data.revisions import storage

SAMPLE = Path(__file__).resolve().parents[1]/"profiles"/"device_member_words_886"
DATA = read_profile(str(SAMPLE))["data"]
OPTIONS = {k:v for k,v in read_profile(str(SAMPLE))["metrics"]["metrics"][0].items() if k not in {"id","module"}}


def text_source(i=0, *, site="A", tag="热", period="2026-01", text="温度正常"):
    return {"site":site,"device":f"seed-{i}","fault_tag":tag,"period":period,"remarks":text}


def member(rules=None):
    return tr.MemberReview(tr.Rules.parse({**OPTIONS,**(rules or {})},DATA))


def words(result):
    return {(r["record_scope"],r["region"],r["theme"],r["word_slot"]): r for r in result[tr.MEMBER_WORDS]}


def test_budget_limits_and_exact_reuse_signature(monkeypatch):
    monkeypatch.setenv("DAT_TOPIC_MEMBER_MAX_SCAN_ROWS","12")
    monkeypatch.setenv("DAT_TOPIC_MEMBER_MAX_SPOOL_MIB","2")
    monkeypatch.setenv("DAT_TOPIC_MEMBER_MAX_WORD_WORK","30")
    collector = member({"topic_review_words":["温度","温温"]})
    try:
        for i in range(8):
            collector.add(text_source(text="温温温"))
        raw = collector.finish()
    finally:
        collector.close()
    result = words(raw)["exact_members","A","热",2]
    assert (result["sample_size"],result["matching_records"],result["overlap_occurrences"]) == (8,8,16)
    counts = raw[tr.MEMBER_SCOPES][0]
    assert counts["scan_row_limit"] == 12 and counts["spool_budget_bytes"] == 2*1024**2
    assert counts["spool_bytes"] <= counts["spool_limit_bytes"]
    assert counts["word_work"] == 9 and counts["word_work_limit"] == 30  # shared cache, not two passes
    assert reusable_result(raw)
    assert not reusable_result({k:v for k,v in raw.items() if k != tr.MEMBER_SCOPES})
    monkeypatch.setenv("DAT_TOPIC_MEMBER_MAX_SCAN_ROWS","7")
    assert not reusable_result(raw)
    with pytest.raises(ValueError,match=r"来源已确认 8 行"):
        tr.MemberBudget.deployment().check_scan(8,trusted=True)
    monkeypatch.setenv("DAT_TOPIC_MEMBER_MAX_SCAN_ROWS","12")
    monkeypatch.setenv("DAT_TOPIC_MEMBER_MAX_WORD_WORK","8")
    assert not reusable_result(raw)
    fresh = member({"topic_review_words":["温度","温温"]})
    try:
        with pytest.raises(ValueError,match="词匹配工作上限 8"):
            fresh.add(text_source(text="温温温"))
    finally:
        fresh.close()


def test_disk_budget_covers_physical_spool_and_cleans_on_failure(monkeypatch,tmp_path):
    monkeypatch.setenv("DAT_TOPIC_MEMBER_MAX_SPOOL_MIB","1")
    profile = tmp_path/"profiles"/"members"
    profile.mkdir(parents=True)
    collector=tr.MemberReview(tr.Rules.parse(OPTIONS,DATA),profile=profile)
    try:
        with pytest.raises(ValueError,match=r"临时盘额度 1,048,576 字节"):
            for i in range(6000):
                collector.add(text_source(i,text="温度"+"长"*390+str(i)))
    finally:
        collector.close()
    assert not list((storage(profile)/"member-scratch").iterdir())


def test_owner_large_original_cases(monkeypatch):
    if os.getenv("DAT_RUN_MEMBER_906_ORIGINAL") != "1":
        pytest.skip("manual pressure regression; set DAT_RUN_MEMBER_906_ORIGINAL=1")
    monkeypatch.setenv("DAT_TOPIC_MEMBER_MAX_SCAN_ROWS","300000")
    singleton = member({"topic_review_words":["温度"]})
    try:
        row = text_source()
        for _ in range(250_001):
            singleton.add(row)
        result = words(singleton.finish())
        for scope in ("all","exact_members"):
            val = result[scope,"A","热",1]
            assert tuple(val[k] for k in ("sample_size","matching_records","overlap_occurrences","hit_pct")) == (250_001,250_001,250_001,100)
    finally:
        singleton.close()

    def facts():
        for i in range(131_072):
            yield text_source(i,text="温度高温度高")
        for i in reversed(range(131_072)):
            yield text_source(i,tag="提示",period="2026-02",text="温度高温度高")
        yield text_source(site="B",text="温度高温度高")

    def pages():
        window=[]
        for row in facts():
            window.append({"_source":row})
            if len(window)==8192:
                yield window
                window = []
        if window:
            yield window

    for window in ("combined","per_month"):
        params = {**OPTIONS, "topic_review_words":["温度"], "topic_review_member_window":window}
        if window == "per_month":
            params["topic_review_member_month_field"]="period"
        config = MetricDefinition(id="test",module="topic_facts",params=params)
        output = Module().normalize_pages(config,pages(),{"data_profile":DATA})
        scope=output[tr.MEMBER_SCOPES][0]
        wt=words(output)
        assert scope["input_rows"] == 262_145 and scope["member_rows"] == (262_144 if window=="combined" else 0)
        assert wt["exact_members","B","热",1]["sample_size"] == 0
        if window=="combined":
            for group in ("热","提示"):
                assert wt["exact_members","A",group,1]["sample_size"] == 131_072
            assert sum(wt["exact_members","A",group,1]["overlap_occurrences"] for group in ("热","提示")) == 524_288


def test_actual_owner_stop_releases_member_spool(tmp_path,monkeypatch):
    api=importlib.import_module("terminator.api.app")
    profiles=tmp_path/"profiles"
    profile=profiles/"member_cancel"
    shutil.copytree(SAMPLE,profile)
    monkeypatch.setattr(api,"PROFILES_DIR",profiles)
    monkeypatch.setattr(api,"REPO_ROOT",tmp_path)
    monkeypatch.setattr(api,"_jobs",{})
    entered, release = Event(), Event()
    old = tr.MemberReview.add
    def hold(self,source):
        old(self,source)
        if not entered.is_set():
            entered.set()
            assert release.wait(8)
    monkeypatch.setattr(tr.MemberReview,"add",hold)
    with TestClient(api.create_app()) as client:
        sent=client.post(f"/api/profiles/{profile.name}/import",files={"file":("inspection.csv",(SAMPLE/"sample.csv").read_bytes())})
        assert sent.is_success,sent.text
        ident=client.post("/api/reports/run",json={"profile":profile.name}).raise_for_status().json()["jobId"]
        try:
            assert entered.wait(12)
            reply=client.post(f"/api/reports/jobs/{ident}/cancel").raise_for_status().json()
            assert reply["status"]=="cancelling",reply
        finally:
            release.set()
        deadline=monotonic()+12
        while monotonic()<deadline:
            job=client.get(f"/api/reports/jobs/{ident}").raise_for_status().json()
            if job["status"] not in {"queued","running","cancelling"}:
                break
            sleep(.04)
        assert job["status"]=="cancelled" and not job["outputs"],job
        assert not client.get("/api/reports/history",params={"profile":profile.name}).json()["entries"]
    assert not list((storage(profile)/"member-scratch").iterdir())
    print(f"real #906 member-spool stop: {ident} cancelled, no attachment or retained SQLite")


def test_report_stage_continues_only_under_the_same_member_budget(tmp_path, monkeypatch):
    import csv

    from terminator.agent_core import TerminatorAgent
    from terminator.analysis.metrics.standalone.result_projection import Module as Projection

    monkeypatch.setenv("DAT_TOPIC_MEMBER_MAX_SCAN_ROWS", "100")
    collector = member()
    try:
        with (SAMPLE/"sample.csv").open(encoding="utf-8",newline="") as fp:
            for row in csv.DictReader(fp):
                collector.add(row)
        source = {"id":"member_words", **collector.finish()}
    finally:
        collector.close()
    definition = read_profile(str(SAMPLE))["metrics"]["metrics"][1]
    projection = MetricDefinition(id=definition["id"], module=definition["module"],
                                  inputs=definition["inputs"],
                                  params={k:v for k,v in definition.items() if k not in {"id","module","inputs"}})
    values = {"member_words": source, definition["id"]: Projection().normalize(
        projection, {}, {"metric_inputs":{"source":source}})}

    class FrozenMetrics:
        def reader(self, stage):
            return {"results":values,"focus":None} if stage == "metrics" else None

        def writer(self, *args):
            pass

        def seal_files(self, *args):
            pass

    def no_new_read(*args, **kwargs):
        pytest.fail("the matching restored metric receipt must not scan its source")
    monkeypatch.setattr(TerminatorAgent, "analyze", no_new_read)
    agent = TerminatorAgent()
    outputs = agent.generate_report(tmp_path/"same", profile_path=str(SAMPLE), resume=FrozenMetrics())
    assert any(p.suffix==".xlsx" and p.is_file() for p in outputs.values())
    monkeypatch.setenv("DAT_TOPIC_MEMBER_MAX_SCAN_ROWS", "4")
    with pytest.raises(ValueError,match="部署预算.*重新开始"):
        agent.generate_report(tmp_path/"lowered", profile_path=str(SAMPLE), resume=FrozenMetrics())
    assert not (tmp_path/"lowered").exists()
