"""重建索引前能真的导出一份备份（issue #52）。

现象：「重建索引，整份替换现有数据」写着「请先备份」，界面上却没有地方可以备份。

改法：
- 后端 GET /api/profiles/{name}/backup → 用 elasticsearch helpers.scan 把索引里
  全部记录流成 JSONL（每行 {"_id", "_source"}），Content-Disposition 带中文安全名。
- 前端 ImportDataModal 的「重建索引」勾选下方加一个「先导出一次备份（JSONL）」链接。
"""

from __future__ import annotations

import importlib
import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

app_module = importlib.import_module("terminator.api.app")
ROOT = Path(__file__).resolve().parents[1]
MODAL = ROOT / "web" / "src" / "components" / "ImportDataModal.tsx"
CSS = ROOT / "web" / "src" / "index.css"


@pytest.fixture()
def client() -> TestClient:
    return TestClient(app_module.app)


def test_unknown_profile_backup_is_404(client: TestClient) -> None:
    res = client.get("/api/profiles/zz_no_such_profile/backup")
    assert res.status_code == 404


def test_es_unreachable_backup_is_503(client: TestClient, monkeypatch) -> None:
    from terminator.api import modules as api_modules

    monkeypatch.setattr(api_modules, "es_reachable", lambda *a, **k: False)
    res = client.get("/api/profiles/mock_library/backup")
    assert res.status_code == 503
    assert "Elasticsearch" in res.json()["detail"] or "备份" in res.json()["detail"]


def test_backup_streams_jsonl_when_index_exists(client: TestClient, monkeypatch) -> None:
    import elasticsearch.helpers as es_helpers
    from terminator.api import modules as api_modules
    from terminator.data import es_client as es_client_module

    monkeypatch.setattr(api_modules, "es_reachable", lambda *a, **k: True)

    class FakeIndices:
        def exists(self, index: str) -> bool:
            assert index == "mock_library_loans"
            return True

    class FakeES:
        indices = FakeIndices()

    monkeypatch.setattr(es_client_module, "create_es_client", lambda *a, **k: FakeES())
    monkeypatch.setattr(
        es_helpers,
        "scan",
        lambda es, index, query: iter(
            [
                {"_id": "a1", "_source": {"name": "甲", "count": 3}},
                {"_id": "b2", "_source": {"name": "乙", "count": 4}},
            ]
        ),
    )

    res = client.get("/api/profiles/mock_library/backup")
    assert res.status_code == 200
    assert res.headers["content-type"].startswith("application/x-ndjson")
    assert "attachment" in res.headers["content-disposition"]
    rows = [json.loads(line) for line in res.text.splitlines() if line.strip()]
    assert rows == [
        {"_id": "a1", "_source": {"name": "甲", "count": 3}},
        {"_id": "b2", "_source": {"name": "乙", "count": 4}},
    ]


def test_backup_missing_index_is_404(client: TestClient, monkeypatch) -> None:
    from terminator.api import modules as api_modules
    from terminator.data import es_client as es_client_module

    monkeypatch.setattr(api_modules, "es_reachable", lambda *a, **k: True)

    class FakeIndices:
        def exists(self, index: str) -> bool:
            return False

    class FakeES:
        indices = FakeIndices()

    monkeypatch.setattr(es_client_module, "create_es_client", lambda *a, **k: FakeES())
    res = client.get("/api/profiles/mock_library/backup")
    assert res.status_code == 404
    assert "mock_library_loans" in res.json()["detail"]


def test_frontend_offers_backup_link_next_to_recreate() -> None:
    src = MODAL.read_text(encoding="utf-8")
    assert "/backup" in src and "encodeURIComponent(profile)" in src
    assert "先导出一次备份" in src
    assert "DownloadOutlined" in src
    # 链接放在「重建索引」勾选区下面
    a = src.index("import-recreate")
    b = src.index("import-backup-row")
    assert a < b


def test_backup_row_styles_exist() -> None:
    css = CSS.read_text(encoding="utf-8")
    assert ".import-backup-row" in css
    assert ".import-backup-link" in css
