from __future__ import annotations

import os
import uuid
from pathlib import Path

import openpyxl
import pytest
from elasticsearch import Elasticsearch

from terminator.data import importer as imp
from terminator.data.importer import import_excel_to_es

ES_URL = os.environ.get("TEST_ES_URL", "")
COLUMNS = ["loan_date", "branch_name", "book_category", "reader_type"]


def _es() -> Elasticsearch:
    if not ES_URL:
        pytest.skip("请指定独立测试集群 TEST_ES_URL")
    es = Elasticsearch(ES_URL, request_timeout=60)
    if not es.ping():
        pytest.skip("ES 没起来")
    return es


def _xlsx(path: Path, rows: list[list[str]]) -> Path:
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.append(COLUMNS)
    for row in rows:
        ws.append(row)
    wb.save(path)
    return path


def _count(es: Elasticsearch, index: str) -> int:
    return es.count(index=index)["count"] if es.indices.exists(index=index) else -1


@pytest.fixture()
def env(tmp_path: Path):
    es = _es()
    index = f"pytest_252s_{uuid.uuid4().hex[:8]}"
    cfg = {
        "adapter": "excel",
        "es_index": index,
        "date_field": "loan_date",
        "required_fields": COLUMNS,
        "field_types": {name: "date" if name == "loan_date" else "keyword" for name in COLUMNS},
    }

    def cleanup():
        try:
            for name in es.indices.get_alias(index=f"{index}*"):
                es.indices.delete(index=name)
        except Exception:
            pass

    cleanup()
    yield es, cfg, index, tmp_path
    cleanup()


class TestRecreateDoesNotDestroyOnFailure:
    def test_write_failure_keeps_old_data(self, env, monkeypatch) -> None:
        es, cfg, index, tmp = env
        src = _xlsx(tmp / "a.xlsx", [["2026-06-01", "东馆", "小说", "学生"],
                                     ["2026-06-02", "西馆", "科普", "教师"]])
        import_excel_to_es(es, index, src, adapter_id=cfg.get("adapter"), profile=cfg)
        assert _count(es, index) == 2

        real = imp._bulk_import_chunk

        def half_then_boom(es_, idx, records, chunk, identity=None):
            it = iter(records)
            real(es_, idx, [next(it)], chunk)
            raise ConnectionError("模拟：写到一半 ES 断了")

        monkeypatch.setattr(imp, "_bulk_import_chunk", half_then_boom)
        with pytest.raises(ConnectionError):
            import_excel_to_es(
                es, index, src, adapter_id=cfg.get("adapter"), recreate_index=True, profile=cfg
            )
        monkeypatch.setattr(imp, "_bulk_import_chunk", real)

        assert _count(es, index) == 2, "recreate 失败之后旧数据没了"

    def test_write_failure_leaves_no_staging_residue(self, env, monkeypatch) -> None:
        """失败之后不该留一堆临时索引让用户自己清。"""
        es, cfg, index, tmp = env
        src = _xlsx(tmp / "a.xlsx", [["2026-06-01", "东馆", "小说", "学生"]])
        import_excel_to_es(es, index, src, adapter_id=cfg.get("adapter"), profile=cfg)

        real = imp._bulk_import_chunk
        monkeypatch.setattr(
            imp, "_bulk_import_chunk",
            lambda *a, **k: (_ for _ in ()).throw(ConnectionError("断了")),
        )
        with pytest.raises(ConnectionError):
            import_excel_to_es(
                es, index, src, adapter_id=cfg.get("adapter"), recreate_index=True, profile=cfg
            )
        monkeypatch.setattr(imp, "_bulk_import_chunk", real)

        residue = [n for n in es.indices.get_alias(index=f"{index}*") if n != index]
        assert residue == [], f"失败之后留下临时索引：{residue}"


class TestValidationFailureNeverTouchesIndex:
    def test_bad_file_keeps_index_and_creates_nothing(self, env, tmp_path: Path) -> None:
        es, cfg, index, tmp = env
        good = _xlsx(tmp / "a.xlsx", [["2026-06-01", "东馆", "小说", "学生"]])
        import_excel_to_es(es, index, good, adapter_id=cfg.get("adapter"), profile=cfg)
        assert _count(es, index) == 1

        bad = tmp / "bad.xlsx"
        wb = openpyxl.Workbook()
        wb.active.append(["完全没有必需的列"])
        wb.active.append(["x"])
        wb.save(bad)

        with pytest.raises(ValueError):
            import_excel_to_es(
                es, index, bad, adapter_id=cfg.get("adapter"), recreate_index=True, profile=cfg
            )
        assert _count(es, index) == 1
        residue = [n for n in es.indices.get_alias(index=f"{index}*") if n != index]
        assert residue == [], f"校验失败却建了索引：{residue}"


class TestRecreateSuccessPath:
    def test_replaces_and_cleans_up(self, env) -> None:
        """成功路径：旧数据被替换，不留临时索引。"""
        es, cfg, index, tmp = env
        old = _xlsx(tmp / "a.xlsx", [["2026-06-01", "东馆", "小说", "学生"]])
        import_excel_to_es(es, index, old, adapter_id=cfg.get("adapter"), profile=cfg)
        assert _count(es, index) == 1

        new = _xlsx(tmp / "b.xlsx", [
            ["2026-07-01", "A馆", "小说", "学生"],
            ["2026-07-02", "B馆", "科普", "教师"],
            ["2026-07-03", "C馆", "杂志", "退休"],
        ])
        r = import_excel_to_es(
            es, index, new, adapter_id=cfg.get("adapter"), recreate_index=True, profile=cfg
        )
        assert r["success"] == 3
        assert _count(es, index) == 3, "旧的一条该被替换掉"

        residue = [n for n in es.indices.get_alias(index=f"{index}*") if n != index]
        assert residue == [], f"留下临时索引没清：{residue}"

    def test_first_import_with_recreate_works(self, env) -> None:
        """索引原本不存在时，recreate 也该正常工作（不能因为「没旧的可保护」就炸）。"""
        es, cfg, index, tmp = env
        src = _xlsx(tmp / "a.xlsx", [["2026-06-01", "东馆", "小说", "学生"],
                                     ["2026-06-02", "西馆", "科普", "教师"]])
        r = import_excel_to_es(
            es, index, src, adapter_id=cfg.get("adapter"), recreate_index=True, profile=cfg
        )
        assert r["success"] == 2
        assert _count(es, index) == 2
        residue = [n for n in es.indices.get_alias(index=f"{index}*") if n != index]
        assert residue == [], f"留下临时索引：{residue}"
