from __future__ import annotations

import importlib
import json
from pathlib import Path
from types import SimpleNamespace

import pytest
from elasticsearch import NotFoundError
from fastapi.testclient import TestClient

from terminator.api import modules
from terminator.data import es_client

app_module = importlib.import_module("terminator.api.app")
ROOT = Path(__file__).resolve().parents[1]
MODAL = ROOT / "web" / "src" / "components" / "ImportDataModal.tsx"
CSS = ROOT / "web" / "src" / "components" / "ImportDataModal.css"
URL = "/api/profiles/mock_library/backup"


def page(*hits, total=2, cursor="first", **changes):
    return {
        "_scroll_id": cursor,
        "hits": {"total": {"value": total, "relation": "eq"}, "hits": list(hits)},
        "_shards": {"failed": 0, "successful": 1, "total": 1},
        "timed_out": False,
        **changes,
    }


A = {"_id": "a1", "_source": {"name": "甲", "count": 3}}
B = {"_id": "b2", "_source": {"name": "乙", "count": 4}}


class Index:
    def __init__(self):
        self.pages = []
        self.cleared = []
        self.closed = False

    def next_page(self):
        result = self.pages.pop(0)
        if isinstance(result, Exception):
            raise result
        return result

    def search(self, *, index, body, scroll):
        assert index == "mock_library_loans"
        assert body["track_total_hits"] is True
        return self.next_page()

    def scroll(self, *, scroll_id, scroll):
        return self.next_page()

    def clear_scroll(self, *, scroll_id):
        self.cleared.append(scroll_id)

    def close(self):
        self.closed = True


@pytest.fixture()
def index(monkeypatch):
    source = Index()
    monkeypatch.setattr(modules, "es_reachable", lambda cfg: True)
    monkeypatch.setattr(es_client, "create_es_client", lambda settings: source)
    return source


@pytest.fixture()
def client() -> TestClient:
    return TestClient(app_module.app)


def test_unknown_profile_backup_is_404(client):
    assert client.get("/api/profiles/zz_no_such_profile/backup").status_code == 404


def test_es_unreachable_backup_is_503(client, monkeypatch):
    monkeypatch.setattr(modules, "es_reachable", lambda cfg: False)
    assert client.get(URL).status_code == 503


def test_backup_streams_verified_jsonl_and_closes_resources(client, index):
    index.pages = [page(A), page(B, cursor="second"), page(cursor="last")]
    res = client.get(URL)
    assert res.status_code == 200
    assert res.headers["content-type"].startswith("application/x-ndjson")
    assert "attachment" in res.headers["content-disposition"]
    assert res.headers["cache-control"] == "no-store"
    assert res.headers["x-backup-records"] == "2"
    assert int(res.headers["content-length"]) == len(res.content)
    assert [json.loads(line) for line in res.content.splitlines()] == [A, B]
    assert index.closed and index.cleared == ["last"]


def test_empty_index_is_a_complete_zero_record_backup(client, index):
    index.pages = [page(total=0)]
    res = client.get(URL)
    assert res.status_code == 200
    assert res.content == b"" and res.headers["x-backup-records"] == "0"
    assert index.closed and index.cleared == ["first"]


def missing():
    return NotFoundError("missing", meta=SimpleNamespace(status=404), body={})


def test_missing_index_is_404(client, index):
    index.pages = [missing()]
    response = client.get(URL)
    assert response.status_code == 404
    assert "mock_library_loans" in response.json()["detail"]
    assert index.closed


@pytest.mark.parametrize("failure", [
    missing(), page(B, timed_out=True), page(B, terminated_early=True), page(),
    page(B, _shards={"failed": 1, "successful": 1, "total": 2}),
    page(B, _shards={"failed": 0, "successful": 1, "total": 2}),
    page({"_id": "lost"}), page({"_source": {}}), OSError("storage unavailable"),
])
def test_partial_download_is_never_an_attachment(client, index, failure):
    index.pages = [page(A), failure, page()]
    res = client.get(URL)
    assert res.status_code == 503
    assert "content-disposition" not in res.headers and "x-backup-records" not in res.headers
    assert "暂勿重建" in res.json()["detail"]
    assert "甲" not in res.text and "storage unavailable" not in res.text
    assert index.closed and index.cleared == ["first"]


def test_inexact_total_cannot_certify_a_backup(client, index):
    first = page(A, total=1)
    first["hits"]["total"]["relation"] = "gte"
    index.pages = [first, page()]
    assert client.get(URL).status_code == 503
    assert index.closed and index.cleared == ["first"]


def test_frontend_offers_backup_link_next_to_recreate() -> None:
    src = MODAL.read_text(encoding="utf-8")
    assert "/backup" in src and "encodeURIComponent(profile)" in src
    assert "先导出一次备份" in src
    assert "DownloadOutlined" in src
    a = src.index("import-recreate")
    b = src.index("import-backup-row")
    assert a < b


def test_backup_row_styles_exist() -> None:
    css = CSS.read_text(encoding="utf-8")
    assert ".import-backup-row" in css
    assert ".import-backup-link" in css


def test_metric_scroll_keeps_complete_result_and_releases_last_cursor(index):
    from terminator.analysis.metrics.execution import _scroll

    index.pages = [page(A), page(B, cursor="next"), page(cursor="end")]
    result = _scroll(index, "mock_library_loans", {"track_total_hits": True})
    assert result["hits"]["hits"] == [A, B]
    assert result["hits"]["total"] == {"value": 2, "relation": "eq"}
    assert index.cleared == ["end"]


def test_metric_scroll_checks_the_final_empty_page(index):
    from terminator.analysis.metrics.execution import _scroll

    index.pages = [page(A, B), page(cursor="end", timed_out=True)]
    with pytest.raises(es_client.IncompleteSearch):
        _scroll(index, "mock_library_loans", {"track_total_hits": True})
    assert index.cleared == ["end"]


@pytest.mark.asyncio
async def test_download_closes_spilled_file_on_disconnect():
    from tempfile import SpooledTemporaryFile

    from terminator.api.backup import BackupDownload

    file = SpooledTemporaryFile(max_size=1)
    file.write(b"{}\n")
    response = BackupDownload(file, "library", 1)

    async def send(event):
        if event["type"] == "http.response.body":
            raise RuntimeError("cancelled")

    async def receive():
        return {"type": "http.disconnect"}

    with pytest.raises(RuntimeError, match="cancelled"):
        await response({"type": "http", "asgi": {"spec_version": "2.4"}}, receive, send)
    assert file.closed


@pytest.mark.parametrize("failure", [{"terminated_early": True}, {"_shards": {"failed": 0, "successful": 1, "total": 2}}])
def test_final_empty_page_must_also_be_complete(client, index, failure):
    index.pages = [page(A, B), page(cursor="end", **failure)]
    res = client.get(URL)
    assert res.status_code == 503
    assert "content-disposition" not in res.headers
    assert index.closed and index.cleared == ["end"]
