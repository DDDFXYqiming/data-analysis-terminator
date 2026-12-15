"""#53：空白档案导入后自动回填字段池；#48：历史报告导入可直接选目录。

#53 原来：空白档案导完数据，字段池还是空的（导入不写 field_types），建指标时字段只能手打。
现在：导入成功后若字段池为空，后端按文件表头回填 required_fields/field_types/field_roles，
     返回 fieldsRecognized，前端在结果里显示「已识别 N 个字段」并刷新档案。

#48 原来：历史报告的「导入报告」要手填服务器绝对路径。
现在：默认给「允许导入目录」下可选的报告目录下拉（GET /api/reports/history/import-candidates），
     手填路径收进「找不到？手动填写服务器绝对路径」。
"""

from __future__ import annotations

import io
import json
from pathlib import Path

import openpyxl
import pytest
from fastapi.testclient import TestClient

from terminator.api.app import create_app

ROOT = Path(__file__).resolve().parents[1]
APP = ROOT / "web" / "src" / "App.tsx"
MODAL = ROOT / "web" / "src" / "components" / "ImportDataModal.tsx"
HISTORY = ROOT / "web" / "src" / "components" / "HistoryReports.tsx"
API_TS = ROOT / "web" / "src" / "api.ts"


@pytest.fixture()
def client(tmp_path, monkeypatch):
    import sys

    import terminator.api.app  # noqa: F401 — 确保模块已加载

    app_mod = sys.modules["terminator.api.app"]
    profiles = tmp_path / "profiles"
    profiles.mkdir()
    monkeypatch.setattr(app_mod, "PROFILES_DIR", profiles)
    monkeypatch.setattr(app_mod, "REPO_ROOT", tmp_path)
    return TestClient(create_app()), profiles


def _blank_profile(profiles: Path, name: str = "blank_probe") -> Path:
    resp = None
    return profiles / name


def _xlsx_bytes(rows: list[list[object]]) -> bytes:
    book = openpyxl.Workbook()
    sheet = book.active
    for row in rows:
        sheet.append(row)
    buf = io.BytesIO()
    book.save(buf)
    return buf.getvalue()


# ---------- 后端：回填 ----------


def test_backfill_fills_empty_field_pool() -> None:
    from terminator.api.app import _backfill_field_pool
    import tempfile

    with tempfile.TemporaryDirectory() as tmp:
        target = Path(tmp) / "blank"
        target.mkdir()
        (target / "data.yaml").write_text(
            "adapter: excel\nes_index: blank_index\nrequired_fields: []\n", encoding="utf-8"
        )
        (target / "metrics.yaml").write_text("metrics: []\n", encoding="utf-8")
        (target / "report.yaml").write_text("title: t\nchapters: []\noutputs: {}\n", encoding="utf-8")
        (target / "render.yaml").write_text("theme: {}\n", encoding="utf-8")
        headers = ["订单号", "金额", "下单日期"]
        rows = [["A1", "12.5", "2026-01-01"], ["A2", "9", "2026-01-02"]]
        names = _backfill_field_pool(target, headers, {}, rows)
        assert names == ["订单号", "金额", "下单日期"]
        data = json.loads(json.dumps(__import__("yaml").safe_load((target / "data.yaml").read_text(encoding="utf-8")), ensure_ascii=False))
        assert data["adapter"] == "field_pool"
        assert data["required_fields"] == names
        assert data["field_types"]["金额"] == "number"
        assert data["field_types"]["下单日期"] == "datetime"
        assert data["field_types"]["订单号"] == "string"
        assert data["field_roles"]["金额"] == "calculate"
        assert data["field_aliases"]["订单号"] == "订单号"


def test_backfill_does_not_touch_existing_pool() -> None:
    from terminator.api.app import _backfill_field_pool
    import tempfile
    import yaml

    with tempfile.TemporaryDirectory() as tmp:
        target = Path(tmp) / "has"
        target.mkdir()
        (target / "data.yaml").write_text(
            "adapter: excel\nes_index: x\nrequired_fields: [a]\nfield_types: {a: string}\n",
            encoding="utf-8",
        )
        (target / "metrics.yaml").write_text("metrics: []\n", encoding="utf-8")
        (target / "report.yaml").write_text("title: t\nchapters: []\noutputs: {}\n", encoding="utf-8")
        (target / "render.yaml").write_text("theme: {}\n", encoding="utf-8")
        assert _backfill_field_pool(target, ["b"], {}, [["1"]]) == []
        data = yaml.safe_load((target / "data.yaml").read_text(encoding="utf-8"))
        assert data["required_fields"] == ["a"]
        assert data["field_types"] == {"a": "string"}


def test_backfill_uses_mapping_target_names() -> None:
    from terminator.api.app import _backfill_field_pool
    import tempfile
    import yaml

    with tempfile.TemporaryDirectory() as tmp:
        target = Path(tmp) / "mapped"
        target.mkdir()
        (target / "data.yaml").write_text("es_index: x\n", encoding="utf-8")
        (target / "metrics.yaml").write_text("metrics: []\n", encoding="utf-8")
        (target / "report.yaml").write_text("title: t\nchapters: []\noutputs: {}\n", encoding="utf-8")
        (target / "render.yaml").write_text("theme: {}\n", encoding="utf-8")
        names = _backfill_field_pool(target, ["OrderNo", "Amt"], {"OrderNo": "订单号"}, [["A1", "3"]])
        assert names == ["订单号", "Amt"]
        data = yaml.safe_load((target / "data.yaml").read_text(encoding="utf-8"))
        assert data["field_aliases"]["OrderNo"] == "订单号"
        assert data["field_types"]["Amt"] == "number"


# ---------- 前端：显示与入口 ----------


def test_modal_shows_fields_recognized() -> None:
    src = MODAL.read_text(encoding="utf-8")
    assert "fieldsRecognized" in src
    assert "已识别 {result.fieldsRecognized!.length} 个字段" in src
    assert "「数据结构」页" in src


def test_app_refreshes_profile_after_import() -> None:
    src = APP.read_text(encoding="utf-8")
    at = src.index("onImported={() => {")
    chunk = src[at: at + 500]
    assert "fetchProfile(profile)" in chunk
    assert "applyProfileMetrics(full)" in chunk


def test_history_import_uses_candidates_first() -> None:
    src = HISTORY.read_text(encoding="utf-8")
    assert "fetchHistoryImportCandidates" in src
    assert "选择报告目录" in src
    assert "手动填写服务器绝对路径" in src
    # 绝对路径输入仍在，但藏在 manual 分支里
    assert "source 目录（绝对路径）" not in src
    assert "来源目录（绝对路径）" in src


def test_api_exposes_candidates_call() -> None:
    src = API_TS.read_text(encoding="utf-8")
    assert "fetchHistoryImportCandidates" in src
    assert "/api/reports/history/import-candidates" in src


def test_candidates_endpoint_lists_report_dirs(client, tmp_path) -> None:
    api, profiles = client
    import_root = tmp_path / "import"
    candidate = import_root / "report_20261201_100000"
    (candidate / "markdown").mkdir(parents=True)
    (candidate / "markdown" / "a.md").write_text("x", encoding="utf-8")
    (import_root / "not_a_report").mkdir()
    (import_root / "not_a_report" / "notes.txt").write_text("x", encoding="utf-8")

    resp = api.get("/api/reports/history/import-candidates")
    assert resp.status_code == 200, resp.text
    body = resp.json()
    paths = [c["path"] for c in body["candidates"]]
    assert any(p.endswith("report_20261201_100000") for p in paths)
    assert not any("not_a_report" in p for p in paths)
    assert all("formats" in c and "name" in c for c in body["candidates"])
    assert body["roots"]
