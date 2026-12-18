import os
from contextlib import ExitStack, closing
from datetime import datetime
from io import BytesIO
from uuid import uuid4
from zipfile import ZipFile

import openpyxl
import pytest

from terminator.api.import_archive import read_archive
from terminator.config.settings import Settings
from terminator.data import importer, import_history
from terminator.data.import_history import ImportHistory
from terminator.data.plain_sheet import worksheet_values
from terminator.data.revisions import revision


def pack(files):
    stream = BytesIO()
    with ZipFile(stream, "w") as book:
        for name, text in files.items():
            book.writestr(name, text)
    stream.seek(0)
    return stream


def test_sheet_fast_path_matches_excel_types_and_sparse_cells():
    book = openpyxl.Workbook()
    sheet = book.active
    sheet.append(["key", "note", "when"])
    sheet.append(["0001", "文字 & <数字>", "NA"])
    sheet.append(["0002", None, datetime(2025, 5, 2)])
    sheet.append(["0003", False, "=1+2"])
    sheet.append(["0004", "styled", 3.5])
    sheet["B5"].font = openpyxl.styles.Font(bold=True)
    raw = BytesIO()
    book.save(raw)
    with closing(openpyxl.load_workbook(raw, read_only=True, data_only=True)) as read:
        read.active.reset_dimensions()
        assert list(map(tuple, worksheet_values(read.active))) == list(read.active.values)


def test_member_reuse_requires_intact_superset_and_same_mapping_inputs(monkeypatch, tmp_path):
    target = tmp_path / "profiles" / "test"
    data = {"adapter": "excel", "field_types": {"code": "keyword"}}
    version = ["index", {"0": 1}, 2]
    monkeypatch.setattr(import_history, "revision", lambda *args: version)
    initial = {"a.csv": "code\n01\n", "b.csv": "code\n02\n"}
    state = ImportHistory.open(target, data)
    state.version = ["index", {"0": -1}, 0]
    with closing(read_archive(pack(initial), data, history=state)) as archive:
        state.ids.extend(b"a" * 32)
        state.publish(target, data, {"code": "code"}, archive, {"success": 2, "total": 2})
    def check(files, expected, config=data):
        history = ImportHistory.open(target, config)
        with closing(read_archive(pack(files), config, history=history)) as parsed:
            assert history.reused == expected
            assert parsed.summary["rows"] == len(files)
            parsed.stream.seek(0)
            assert len(parsed.stream.readlines()) == len(files) - expected
    check(initial, 2)
    with ExitStack() as stack:
        archive = stack.enter_context(closing(read_archive(pack(initial), data, history=ImportHistory.open(target, data))))
        for mapping, recreate in (({"code": "other"}, False), ({"code": "code"}, True)):
            full = archive.for_import(stack, data, mapping, recreate)
            assert full.pending_rows == 2
            full.stream.seek(0)
            assert len(full.stream.readlines()) == 2
    check(dict(initial, **{"c.csv": "code\n03\n"}), 2)
    check(dict(initial, **{"a.csv": "code\n09\n"}), 0)
    check({"b.csv": initial["b.csv"]}, 0)
    check(initial, 0, dict(data, required_fields=["code"]))
    version[1]["0"] += 1
    check(initial, 0)
    version[1]["0"] -= 1
    state.path.write_bytes(state.path.read_bytes()[:-1])
    check(initial, 0)


def test_repeated_row_ids_belong_to_the_entire_archive(monkeypatch, tmp_path):
    actions = []
    def save(es, docs, **kwargs):
        actions.extend(doc["_id"] for doc in docs)
        return len(actions), []
    monkeypatch.setattr(importer, "bulk", save)
    history = ImportHistory(tmp_path / "batch", "", None)
    row = {"code": "x"}
    importer._bulk_import_chunk(None, "items", [row, row], history=history)
    importer._bulk_import_chunk(None, "items", [row], history=history)
    assert actions == [actions[0], actions[0] + "#dup1", actions[0] + "#dup2"]


def test_es_revision_tracks_updates_even_when_count_is_unchanged(tmp_path):
    from elasticsearch import Elasticsearch

    url = os.environ.get("TEST_ES_URL")
    if not url:
        pytest.skip("需要独立的 TEST_ES_URL")
    name = f"dat-revision-{uuid4().hex}"
    settings = Settings(ES_URL=url, ES_INDEX=name, ES_USER=None, ES_PASSWORD=None)
    with Elasticsearch(url) as es:
        if not es.ping():
            pytest.skip("测试集群不可用")
        try:
            es.index(index=name, id="item", document={"value": 1}, refresh=True)
            before = revision(tmp_path, {}, settings)
            es.index(index=name, id="item", document={"value": 2}, refresh=True)
            after = revision(tmp_path, {}, settings)
            assert before and after
            assert before[0] == after[0] and before[2] == after[2] == 1
            assert before[1] != after[1]
        finally:
            es.indices.delete(index=name, ignore_unavailable=True)


def test_large_batch_encodes_once_without_changing_es_document(tmp_path):
    from elasticsearch import Elasticsearch

    url = os.environ.get("TEST_ES_URL")
    if not url:
        pytest.skip("需要独立的 TEST_ES_URL")
    name = f"dat-encoded-{uuid4().hex}"
    source = {"title": "词条\n中文", "flag": False, "number": 1.25, "tags": ["A", "B"], "empty": None}
    with Elasticsearch(url) as es:
        if not es.ping():
            pytest.skip("测试集群不可用")
        try:
            assert importer._bulk_import_chunk(es, name, [source, source], parallel=True) == (2, 0)
            key = importer._build_doc_id(source)
            for doc_id in (key, key + "#dup1"):
                assert es.get(index=name, id=doc_id)["_source"] == source
        finally:
            es.indices.delete(index=name, ignore_unavailable=True)


@pytest.mark.parametrize("engine", ["duckdb", "elasticsearch"])
def test_importer_publishes_only_the_increment_and_preserves_duplicates(tmp_path, monkeypatch, engine):

    from terminator.data import dataset

    root = tmp_path / "profiles" / "report"
    root.mkdir(parents=True)
    data = {"engine": engine, "adapter": "field_pool", "required_fields": ["code"],
            "field_types": {"code": "string"}}
    files = {"a.csv": "code\nA\nA\n"}
    mapping = {"code": "code"}
    with ExitStack() as stack:
        if engine == "elasticsearch":
            from elasticsearch import Elasticsearch
            url = os.environ.get("TEST_ES_URL")
            if not url:
                pytest.skip("需要独立的 TEST_ES_URL")
            es = stack.enter_context(Elasticsearch(url))
            if not es.ping():
                pytest.skip("测试集群不可用")
            index = data["es_index"] = f"dat-zip-{uuid4().hex}"
            stack.callback(es.indices.delete, index=index, ignore_unavailable=True)
            settings = Settings(ES_URL=url, ES_INDEX=index, ES_USER=None, ES_PASSWORD=None)
            monkeypatch.setattr(import_history, "get_settings", lambda: settings)
        else:
            data["dataset_id"] = dataset.new_id()
        for old, added in ((0, 2), (2, 1)):
            state = ImportHistory.open(root, data)
            with closing(read_archive(pack(files), data, history=state)) as archive:
                assert state.reused == old
                assert archive.summary["rows"] == old + added
                assert archive.pending_rows == added
                options = archive.write_parts(tmp_path, data, mapping, direct=True)
                config = {**data, **options, "_import_history": state}
                if engine == "elasticsearch":
                    result = importer.import_excel_to_es(es, index, tmp_path, adapter_id="field_pool", profile=config)
                else:
                    result = dataset.import_local(root, config, tmp_path, replace=False)
                assert result["total"] == result["success"] == added
                state.publish(root, data, mapping, archive, result)
                assert state.path.is_file()
            files["b.csv"] = "code\nA\n"
        with closing(read_archive(pack(files), data, history=ImportHistory.open(root, data))) as archive:
            assert archive.history.reused == 3
        if engine == "elasticsearch":
            assert es.count(index=index)["count"] == 3
            es.index(index=index, id="external", document={"code": "Z"}, refresh=True)
            with pytest.raises(ValueError, match="已变化"):
                state.begin(es, index)
            assert not ImportHistory.open(root, data).previous
        else:
            assert dataset.current(root, data).rows == 3


def test_mixed_archive_publishes_actual_merge_order_and_protects_identity_precedence(monkeypatch, tmp_path):
    target = tmp_path / "profiles" / "mixed"
    data = {"engine": "duckdb", "adapter": "field_pool", "field_types": {"code": "keyword"},
            "identity_fields": ["code"]}
    version = ["ds_test", "v1", 1]
    monkeypatch.setattr(import_history, "revision", lambda *args: version.copy())

    def xlsx(key):
        book = openpyxl.Workbook()
        book.active.append(["code"])
        book.active.append([key])
        data = BytesIO()
        book.save(data)
        return data.getvalue()

    first = {"z.xlsx": xlsx("03"), "m.csv": "code\n02\n", "a.xlsx": xlsx("01")}
    initial = ImportHistory.open(target, data)
    with closing(read_archive(pack(first), data, history=initial)) as archive:
        assert list(initial.members) == ["a.xlsx", "m.csv", "z.xlsx"]
        initial.publish(target, data, {"code": "code"}, archive, {"success": 3})

    extra = {**first, "zz.csv": "code\n04\n"}
    state = ImportHistory.open(target, data)
    with closing(read_archive(pack(extra), data, history=state)) as archive:
        assert state.reused == 3 and archive.pending_rows == 1 and archive.summary["rows"] == 4
        version[:] = ["ds_test", "v2", 2]
        state.publish(target, data, {"code": "code"}, archive, {"success": 1})

    for files, reused in ((extra, 4), ({**extra, "b.csv": "code\n05\n"}, 0),
                          ({**extra, "m.csv": "code\n22\n"}, 0)):
        state = ImportHistory.open(target, data)
        with closing(read_archive(pack(files), data, history=state)) as archive:
            assert state.reused == reused and archive.pending_rows == len(files) - reused

    # An old receipt whose member order was ambiguous is not silently repaired.
    import json
    previous = ImportHistory.open(target, data)
    bad = dict(previous.previous, members=dict(reversed(list(previous.previous["members"].items()))))
    previous.path.write_bytes(json.dumps(bad).encode() + b"\n")
    state = ImportHistory.open(target, data)
    with closing(read_archive(pack(extra), data, history=state)) as archive:
        assert state.reused == 0 and archive.pending_rows == 4
