from __future__ import annotations

import os
import uuid
from pathlib import Path
from typing import Any

import pytest
from elasticsearch import Elasticsearch

from terminator.data import importer as imp
from terminator.data.importer import _bulk_import_chunk, import_excel_to_es

ES_URL = os.environ.get("TEST_ES_URL", "")


def _es() -> Elasticsearch:
    if not ES_URL:
        pytest.skip("请指定独立测试集群 TEST_ES_URL")
    es = Elasticsearch(ES_URL, request_timeout=60)
    if not es.ping():
        pytest.skip("ES 没起来")
    return es


def _seed(es: Elasticsearch, index: str, docs: int = 2) -> None:
    if es.indices.exists(index=index):
        es.indices.delete(index=index)
    es.indices.create(index=index, mappings={"properties": {"loan_date": {"type": "date"}}})
    for i in range(docs):
        es.index(index=index, document={"loan_date": f"2026-06-0{i + 1}"})
    es.indices.refresh(index=index)


def _xlsx(path: Path, rows: list[dict[str, Any]]) -> Path:
    import pandas as pd

    pd.DataFrame(rows).to_excel(path, index=False)
    return path


PROFILE = {"field_types": {"loan_date": "date", "branch_name": "keyword"}}


# ---------- 底层事实：全失败不抛异常 ----------


def test_bulk_all_failed_does_not_raise() -> None:
    """**整个 bug 的前提。** 确认了才说明上层必须自己查 `success`。

    `raise_on_error=False` 下，2 条全被拒只是返回 `(0, 2)` —— 没有异常。
    """
    es = _es()
    index = f"mc252_allfail_probe_{uuid.uuid4().hex}"
    if es.indices.exists(index=index):
        es.indices.delete(index=index)
    es.indices.create(index=index, mappings={"properties": {"loan_date": {"type": "date"}}})
    try:
        records = [{"loan_date": "不是日期"}, {"loan_date": "也坏"}]
        success, failed = _bulk_import_chunk(es, index, iter(records), chunk_size=100)
        assert (success, failed) == (0, 2), "全被拒但没抛异常 —— 上层必须自己判"
    finally:
        es.indices.delete(index=index, ignore=[404])


# ---------- 上层必须拦住 ----------


def test_recreate_all_failed_keeps_old_data(tmp_path: Path, monkeypatch) -> None:
    es = _es()
    index = f"mc252_allfail_keep_{uuid.uuid4().hex}"
    _seed(es, index, 2)
    try:
        # 让 bulk 全部「失败」但**不抛异常** —— 这正是 `raise_on_error=False`
        # 在真实场景下的形状。
        monkeypatch.setattr(imp, "_bulk_import_chunk", lambda *a, **k: (0, 2))

        path = _xlsx(tmp_path / "a.xlsx", [{"loan_date": "2026-06-01", "branch_name": "x"}])
        with pytest.raises(ValueError, match="都没能写进索引"):
            import_excel_to_es(
                es, index, path, adapter_id="excel", recreate_index=True, profile=PROFILE
            )

        es.indices.refresh(index=index)
        assert es.count(index=index)["count"] == 2, "旧数据被换掉了"
    finally:
        es.indices.delete(index=index, ignore=[404])


def test_recreate_all_failed_leaves_no_staging(tmp_path: Path, monkeypatch) -> None:
    """失败后不能留下 `__rebuild_*` 残骸 —— 下次重建会撞名。"""
    es = _es()
    index = f"mc252_allfail_residue_{uuid.uuid4().hex}"
    _seed(es, index, 2)
    try:
        monkeypatch.setattr(imp, "_bulk_import_chunk", lambda *a, **k: (0, 2))
        path = _xlsx(tmp_path / "a.xlsx", [{"loan_date": "2026-06-01", "branch_name": "x"}])
        with pytest.raises(ValueError):
            import_excel_to_es(
                es, index, path, adapter_id="excel", recreate_index=True, profile=PROFILE
            )

        # ES 不认通配符删/查，要逐个名字试 —— staging 的格式是
        # `<index>__rebuild_<ts>`，用 `_cat/indices` 按前缀过滤。
        rows = es.cat.indices(index="_all", h="index", format="json")
        leftovers = [r["index"] for r in rows if str(r["index"]).startswith(index)]
        assert leftovers == [index], leftovers
    finally:
        for name in [index]:
            es.indices.delete(index=name, ignore=[404])
        # 残留的 staging 单独清（测试自己造的垃圾自己收）
        for r in es.cat.indices(index="_all", h="index", format="json"):
            if str(r["index"]).startswith("mc252_allfail_residue__"):
                es.indices.delete(index=r["index"], ignore=[404])


def test_recreate_partial_failure_keeps_old_data(tmp_path: Path, monkeypatch) -> None:
    """整份重建出现拒写时，原索引仍应保留完整数据。"""
    es = _es()
    index = f"mc252_partial_ok_{uuid.uuid4().hex}"
    _seed(es, index, 2)
    try:
        def fake_chunk(es_arg, index_arg, records, chunk_size=100, identity=None):
            es_arg.index(index=index_arg, document={"loan_date": "2026-07-01"})
            return 1, 1

        monkeypatch.setattr(imp, "_bulk_import_chunk", fake_chunk)
        path = _xlsx(
            tmp_path / "a.xlsx",
            [{"loan_date": "2026-07-01", "branch_name": "x"}, {"loan_date": "2026-07-02", "branch_name": "y"}],
        )
        with pytest.raises(ValueError, match="拒写 1 条"):
            import_excel_to_es(
                es, index, path, adapter_id="excel", recreate_index=True, profile=PROFILE
            )
        es.indices.refresh(index=index)
        assert es.count(index=index)["count"] == 2, "不完整的重建覆盖了旧索引"
    finally:
        es.indices.delete(index=index, ignore=[404])


def test_non_recreate_all_failed_does_not_raise(tmp_path: Path, monkeypatch) -> None:
    es = _es()
    index = f"mc252_nonrecreate_{uuid.uuid4().hex}"
    _seed(es, index, 2)
    try:
        monkeypatch.setattr(imp, "_bulk_import_chunk", lambda *a, **k: (0, 2))
        path = _xlsx(tmp_path / "a.xlsx", [{"loan_date": "2026-06-01", "branch_name": "x"}])

        result = import_excel_to_es(
            es, index, path, adapter_id="excel", recreate_index=False, profile=PROFILE
        )
        assert result["success"] == 0
        assert result["failed"] == 2

        es.indices.refresh(index=index)
        assert es.count(index=index)["count"] == 2, "非重建本来就不该动旧数据"
    finally:
        es.indices.delete(index=index, ignore=[404])
