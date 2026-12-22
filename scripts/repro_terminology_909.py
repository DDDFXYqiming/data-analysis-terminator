"""Generate and recheck a public synthetic chapter using an isolated local ES 8.x."""

from __future__ import annotations

import hashlib
import io
import json
import os
import sys
from importlib import import_module
from pathlib import Path
from time import monotonic, sleep
from urllib.parse import quote, urlsplit

from docx import Document
from fastapi.testclient import TestClient

from terminator.analysis.metrics.standalone.chapter_summary import Module
from terminator.config.settings import get_settings
from terminator.data.es_client import create_es_client
from terminator.data.es_reuse import observable_revision

INDEX = "synthetic_chapter_terms_909"
PROFILE = "synthetic_chapter_terms_909"
TOKENS = ("风阀", "冷机", "塔扇")
PREFACE = "本期设备维护记录共计三条。"
STABLE = "本月设备按规范由团队巡检，运行数据均可追溯，后续仍然需要按实际记录核查原因。"


def configs():
    kinds = ("trunc", "budget", "shared", "absent", "error")
    names = ("候选截断", "预算耗尽", "沿用共享", "真实无匹配", "原文查询失败")
    params = {
        "module": "chapter_summary",
        "min_numbers": 0,
        "verify_terms": True,
        "inputs": {"统计": "public_counts"},
        "pick": {"统计": ["rows"]},
        "nested_rows": True,
        "row_keys": ["key", "value"],
        "tag_fields": ["topic"],
    }
    definitions = [
        {"id": kind, **params, "chapter_id": kind, "prompt": kind, **config}
        for kind, config in zip(
            kinds,
            (
                {"terminology_policy": "candidate"},
                {"terminology_max_terms": 8, "terminology_max_raw": 1},
                {"terminology_policy": "candidate"},
                {"terminology_max_raw": 3},
                {"terminology_max_raw": 3, "content_field": "declared_text_but_number"},
            ),
            strict=True,
        )
    ]
    return {
        "data": {
            "engine": "elasticsearch",
            "es_index": INDEX,
            "connected_read_only": True,
            "target_month": "2026-02",
            "month_field": "period",
            "date_field": "day",
            "field_types": {
                "content": "keyword",
                "topic": "keyword",
                "team": "keyword",
                "period": "keyword",
                "day": "date",
                "declared_text_but_number": "keyword",
            },
            "row_filters": [{"field": "team", "op": "eq", "value": "desk_public"}],
            "theme_meanings": {term: "通用设备" for term in (*TOKENS, "保温")},
            "terminology_policies": {"candidate": {"max_terms": 2, "max_raw": 3}},
        },
        "metrics": {
            "metrics": [
                {
                    "id": "records",
                    "module": "aggregate",
                    "dimensions": [{"key": "team", "field": "team"}],
                    "measures": [{"key": "n", "op": "count"}],
                },
                {
                    "id": "public_counts",
                    "module": "result_projection",
                    "inputs": {"source": "records"},
                    "row_set": "items",
                    "key_column": "team",
                    "value_column": "n",
                },
                *definitions,
            ]
        },
        "report": {
            "title": "合成设备术语核对",
            "heading_titles": "plain-v1",
            "chapters": [
                {
                    "id": k,
                    "number": i,
                    "title": title,
                    "sections": [
                        {"id": "s_" + k, "title": title, "renderer": "table_section", "metrics": [k]}
                    ],
                }
                for i, (k, title) in enumerate(zip(kinds, names, strict=True), 1)
            ],
            "outputs": {
                n: [{"key": n, "filename": f"words-909.{ext}"}]
                for n, ext in (("html", "html"), ("markdown", "md"), ("docx", "docx"))
            },
        },
        "render": {
            "content_templates": {
                "sections": {f"s_{k}": {"blocks": [{"type": "summary", "metric": k}]} for k in kinds}
            }
        },
    }


def main(directory: Path):
    assert not directory.exists()
    directory.mkdir(parents=True)
    root = directory / "profiles" / PROFILE
    root.mkdir(parents=True)
    for key, value in configs().items():
        (root / (key + ".json")).write_text(json.dumps(value, ensure_ascii=False))
    addr = urlsplit(os.environ["ES_URL"])
    if addr.hostname != "127.0.0.1":
        raise ValueError("只允许专用 loopback 测试服务")
    get_settings.cache_clear()
    with create_es_client() as es:
        assert es.info()["cluster_name"] == "dat-909-term-proof" and not es.indices.exists(index=INDEX)
        es.indices.create(
            index=INDEX,
            settings={"number_of_replicas": 0, "refresh_interval": "-1"},
            mappings={
                "properties": {
                    k: {"type": kind}
                    for k, kind in {
                        "content": "keyword",
                        "topic": "keyword",
                        "team": "keyword",
                        "period": "keyword",
                        "day": "date",
                        "declared_text_but_number": "long",
                    }.items()
                }
            },
        )
        try:
            seed = [
                {"topic": "冷机", "content": "维修完毕", "period": "2026-02", "team": "desk_public"},
                {"topic": "其他", "content": "塔扇旧件", "period": "2026-02", "team": "desk_public"},
                {"topic": "其他", "content": "更换风阀", "period": "2026-02", "team": "desk_public"},
                {"topic": "保温", "content": "保温", "period": "2026-02", "team": "desk_excluded"},
                {"topic": "保温", "content": "保温", "period": "2026-03", "team": "desk_public"},
            ]
            for i, fields in enumerate(seed):
                es.index(
                    index=INDEX,
                    id=str(i + 1),
                    document={"day": f"{fields['period']}-01", "declared_text_but_number": i, **fields},
                )
            es.indices.refresh(index=INDEX)
            assert observable_revision(es, INDEX), "专用 ES 必须能够证明可见范围和版本"
            app = import_module("terminator.api.app")
            app.PROFILES_DIR, app.REPO_ROOT = root.parent, directory
            prompts = []

            def model(self, prompt, facts, max_chars):
                purpose = prompt.splitlines()[0]
                prompts.append(purpose)
                assert "desk_public" in str(facts) and "3" in str(facts), facts
                assert "desk_excluded" not in str(facts), facts
                if purpose in ("absent", "error"):
                    return ("主题是保温。" if purpose == "absent" else "主题是风阀。") + STABLE
                return PREFACE + "主题是风阀、冷机、塔扇。"

            Module._llm = model
            with TestClient(app.create_app()) as client:
                run(client, directory, es, prompts)
        finally:
            es.indices.delete(index=INDEX)


def run(client, directory, es, prompts):
    issued = client.post("/api/reports/run", json={"profile": PROFILE})
    assert issued.is_success, issued.text
    job = issued.json().get("jobId") or issued.json()["id"]
    deadline = monotonic() + 70
    while True:
        response = client.get(f"/api/reports/jobs/{job}")
        assert response.is_success, response.text
        report = response.json()
        if report["status"] not in {"queued", "running"} or monotonic() > deadline:
            break
        sleep(0.25)
    assert report["status"] == "done", report
    assert prompts == ["trunc", "budget", "shared", "absent", "error"]
    forms = {}
    for f in report["outputs"]:
        suffix = Path(f["name"]).suffix
        if suffix in (".md", ".html", ".docx"):
            result = client.get(f"/api/reports/jobs/{job}/files/{quote(f['name'], safe='')}")
            assert result.is_success, result.text
            forms[suffix] = result.content
    assert set(forms) == {".md", ".html", ".docx"}, forms.keys()
    manifest = next(
        x
        for x in (directory / "outputs").glob("*/manifest.json")
        if json.loads(x.read_text())["job_id"] == job
    )
    assert json.loads(manifest.read_text())["mock"] is False
    archive = manifest.parent.name
    params = {"archive": archive, "kind": "html", "filename": "words-909.html"}
    selection = client.get(f"/api/profiles/{PROFILE}/archive-selection", params=params)
    assert selection.is_success, selection.text
    params["version"] = selection.json()["version"]
    url = f"/api/profiles/{PROFILE}/report-terminology"
    for _ in range(20):
        listed = client.get(url, params=params)
        assert listed.is_success, listed.text
        if listed.json():
            break
        sleep(0.15)
    by_metric = {row["metric"]: row for row in listed.json()}
    assert set(by_metric) == {"trunc", "budget", "shared", "absent", "error"}, listed.text
    expected = {
        "trunc": (3, 1, 1, 1, 0, 0, 0),
        "shared": (3, 1, 1, 1, 0, 0, 0),
        "budget": (3, 0, 1, 1, 1, 0, 0),
        "absent": (1, 0, 0, 1, 0, 0, 1),
        "error": (1, 0, 0, 0, 0, 1, 0),
    }
    keys = (
        "candidate_total",
        "truncated_terms",
        "tag_checked",
        "raw_checked",
        "skipped_terms",
        "query_errors",
        "no_match_terms",
    )
    raw_artifact_text = [
        forms[".md"].decode(),
        forms[".html"].decode(),
        "\n".join(p.text for p in Document(io.BytesIO(forms[".docx"])).paragraphs),
    ]
    for metric, answer in expected.items():
        assert tuple(by_metric[metric]["audit"][k] for k in keys) == answer, by_metric[metric]
        a, t, tag, r, sk, err, no = answer
        notice = (
            f"候选 {a}，候选截断 {t}，标签命中 {tag}，原文已查 {r}，"
            f"预算未查 {sk}，查询失败 {err}，无匹配 {no}"
        )
        assert all(notice in text for text in raw_artifact_text), (metric, notice, raw_artifact_text[-1])
    assert all(
        INDEX not in text and "desk_excluded" not in text and "declared_text_but_number" not in text
        for text in raw_artifact_text
    )
    assert all("词面命中不代表研判成立" in text for text in raw_artifact_text)
    assert not any((directory / "outputs" / archive).glob(".*terminology*"))
    before = {
        p: hashlib.sha256(p.read_bytes()).hexdigest()
        for p in (directory / "outputs" / archive).rglob("*")
        if p.is_file()
    }
    # An unrelated index changes the global cluster state, not this frozen view.
    unrelated = INDEX + "_unrelated"
    strict = observable_revision(es, INDEX)
    source = observable_revision(es, INDEX, index_local=True)
    assert strict and source and not es.indices.exists(index=unrelated)
    es.indices.create(index=unrelated, settings={"number_of_replicas": 0})
    try:
        assert observable_revision(es, INDEX) != strict
        assert observable_revision(es, INDEX, index_local=True) == source
        amended = client.post(url, params=params, json={"metric": "budget"})
    finally:
        es.indices.delete(index=unrelated)
    assert amended.is_success and tuple(amended.json()["audit"][k] for k in keys) == (3, 0, 1, 2, 0, 0, 0), (
        amended.text
    )
    assert prompts == ["trunc", "budget", "shared", "absent", "error"]
    denied = client.post(url, params={**params, "version": "0" * 64}, json={"metric": "budget"})
    assert denied.status_code == 409, denied.text
    saved = os.environ["ES_PROFILE_BIND_INDEX"]
    os.environ["ES_PROFILE_BIND_INDEX"] = "unrelated_fixture"
    get_settings.cache_clear()
    try:
        revoked = client.post(url, params=params, json={"metric": "budget"})
        assert revoked.status_code == 403, revoked.text
    finally:
        os.environ["ES_PROFILE_BIND_INDEX"] = saved
        get_settings.cache_clear()
    es.update(index=INDEX, id="3", doc={"content": "切换内容"}, refresh=True)
    changed = client.post(url, params=params, json={"metric": "budget"})
    assert changed.status_code == 409, changed.text
    assert {p: hashlib.sha256(p.read_bytes()).hexdigest() for p in before} == before
    print("909_FORMAL", job, archive, expected, flush=True)
    print(
        "909_RECHECK",
        amended.json()["audit"],
        "模型调用次数",
        len(prompts),
        "版本",
        denied.status_code,
        "撤权",
        revoked.status_code,
        "同量改写",
        changed.status_code,
        flush=True,
    )


if __name__ == "__main__":
    main(Path(sys.argv[1]).resolve())
