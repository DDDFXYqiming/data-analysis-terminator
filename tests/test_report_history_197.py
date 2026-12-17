from __future__ import annotations

import json

import pytest

from terminator.report_history import (
    describe_report_dir,
    read_manifest,
    scan_history,
    write_manifest,
)


def _make_outputs(tmp_path):
    return tmp_path / "outputs"


def _make_report(outputs, name: str, formats=("html", "markdown")) -> "object":
    directory = outputs / name
    for fmt in formats:
        sub = directory / fmt
        sub.mkdir(parents=True, exist_ok=True)
        (sub / f"{fmt}_file.txt").write_text("x", encoding="utf-8")
    return directory


def test_write_manifest_records_profile_and_formats(tmp_path):
    outputs = _make_outputs(tmp_path)
    report = _make_report(outputs, "report_20261212_120000", ("html", "markdown", "ledger"))
    outputs_map = {
        "report": report / "markdown" / "markdown_file.txt",
        "html": report / "html" / "html_file.txt",
        "ledger": report / "ledger" / "ledger_file.txt",
    }
    path = write_manifest(report, profile="mock_library", title="图书月报",
                          outputs=outputs_map, generated_at=1765512000.0)
    assert path.is_file()
    data = json.loads(path.read_text(encoding="utf-8"))
    assert data["profile"] == "mock_library"
    assert data["title"] == "图书月报"
    assert data["formats"] == ["markdown", "html", "ledger"]
    assert data["files"]["report"] == "markdown/markdown_file.txt"


def test_manifest_files_are_relative_not_absolute(tmp_path):
    outputs = _make_outputs(tmp_path)
    report = _make_report(outputs, "report_20261212_120001")
    write_manifest(report, profile="p", outputs={"html": report / "html" / "html_file.txt"})
    data = read_manifest(report)
    assert data is not None
    for rel in data["files"].values():
        assert not rel.startswith("/") and ":" not in rel


def test_manifest_skips_files_outside_report_dir(tmp_path):
    outputs = _make_outputs(tmp_path)
    report = _make_report(outputs, "report_20261212_120002")
    outside = tmp_path / "elsewhere.txt"
    outside.write_text("x", encoding="utf-8")
    write_manifest(report, profile="p", outputs={"outside": outside})
    data = read_manifest(report)
    assert data is not None and data["files"] == {}


def test_scan_marks_old_dirs_as_unknown(tmp_path):
    outputs = _make_outputs(tmp_path)
    _make_report(outputs, "report_20261126_143107")
    entries = scan_history(outputs)
    assert len(entries) == 1
    assert entries[0]["profile"] is None
    assert entries[0]["has_manifest"] is False
    assert entries[0]["generated_at_source"] == "mtime"
    assert entries[0]["formats"] == ["markdown", "html"]


def test_scan_reads_manifest_when_present(tmp_path):
    outputs = _make_outputs(tmp_path)
    report = _make_report(outputs, "report_20261212_130000")
    write_manifest(report, profile="mock_cafe", title="咖啡", outputs={},
                   generated_at=1765512000.0)
    entry = scan_history(outputs)[0]
    assert entry["profile"] == "mock_cafe"
    assert entry["title"] == "咖啡"
    assert entry["has_manifest"] is True
    assert entry["generated_at_source"] == "manifest"


def test_scan_filters_by_profile_without_including_unknown(tmp_path):
    outputs = _make_outputs(tmp_path)
    write_manifest(_make_report(outputs, "report_20261212_130001"), profile="mock_cafe", outputs={})
    _make_report(outputs, "report_20261126_143107")
    entries = scan_history(outputs, profile="mock_cafe")
    assert [item["name"] for item in entries] == ["report_20261212_130001"]


def test_scan_sorts_newest_first(tmp_path):
    outputs = _make_outputs(tmp_path)
    write_manifest(_make_report(outputs, "report_20260101_000000"), profile="a", outputs={},
                   generated_at=1767225600.0)
    write_manifest(_make_report(outputs, "report_20260201_000000"), profile="a", outputs={},
                   generated_at=1769904000.0)
    names = [item["name"] for item in scan_history(outputs)]
    assert names == ["report_20260201_000000", "report_20260101_000000"]


def test_scan_ignores_non_report_dirs(tmp_path):
    outputs = _make_outputs(tmp_path)
    (outputs / "local_profiles").mkdir(parents=True)
    (outputs / "notes.txt").write_text("x", encoding="utf-8")
    _make_report(outputs, "report_20261212_140000")
    assert [item["name"] for item in scan_history(outputs)] == ["report_20261212_140000"]


def test_broken_manifest_is_treated_as_unknown(tmp_path):
    outputs = _make_outputs(tmp_path)
    report = _make_report(outputs, "report_20261212_150000")
    (report / "manifest.json").write_text("{not json", encoding="utf-8")
    entry = scan_history(outputs)[0]
    assert entry["profile"] is None and entry["has_manifest"] is False


def test_manifest_formats_fall_back_to_disk(tmp_path):
    outputs = _make_outputs(tmp_path)
    report = _make_report(outputs, "report_20261212_160000", ("html",))
    write_manifest(report, profile="p", outputs={"ledger": report / "ledger" / "gone.txt"},
                   extra={"formats": ["html", "ledger"]})
    entry = describe_report_dir(report)
    assert entry["formats"] == ["html"]


def test_list_files_only_returns_showable_formats(tmp_path):
    from terminator.report_history import list_files

    outputs = _make_outputs(tmp_path)
    report = _make_report(outputs, "report_20261212_180000", ("html", "markdown", "ledger"))
    (report / "_charts").mkdir()
    (report / "_charts" / "c1.png").write_bytes(b"x")
    write_manifest(report, profile="p", outputs={})

    files = list_files(report)
    formats = {item["format"] for item in files}
    assert formats == {"html", "markdown", "ledger"}
    rels = {item["rel"] for item in files}
    assert not any("_charts" in rel for rel in rels)
    assert "manifest.json" not in rels
    assert all("/" in rel for rel in rels), rels


def test_list_files_empty_when_no_format_dirs(tmp_path):
    from terminator.report_history import list_files

    outputs = _make_outputs(tmp_path)
    report = outputs / "report_20261212_190000"
    report.mkdir(parents=True)
    assert list_files(report) == []


def test_scan_missing_outputs_dir_is_empty(tmp_path):
    assert scan_history(tmp_path / "nope") == []


def test_describe_counts_files_per_format(tmp_path):
    outputs = _make_outputs(tmp_path)
    report = _make_report(outputs, "report_20261212_170000", ("html", "markdown"))
    (report / "html" / "extra.html").write_text("x", encoding="utf-8")
    entry = describe_report_dir(report)
    assert entry["file_counts"]["html"] == 2
    assert entry["file_counts"]["markdown"] == 1


@pytest.mark.parametrize("bad", ["..", "../outputs", "report_x/../../.."])
def test_scan_does_not_escape_outputs_dir(tmp_path, bad):
    outputs = _make_outputs(tmp_path)
    outputs.mkdir(parents=True, exist_ok=True)
    assert scan_history(outputs / bad) == [] or all(
        not item["name"].startswith("..") for item in scan_history(outputs / bad)
    )


def test_adopt_writes_manifest_for_unknown_dir(tmp_path):
    from terminator.report_history import adopt_report_dir

    outputs = _make_outputs(tmp_path)
    report = _make_report(outputs, "report_20261126_143107", ("html", "markdown"))
    assert scan_history(outputs)[0]["profile"] is None

    entry = adopt_report_dir(report, profile="mock_library", title="旧月报")

    assert entry["profile"] == "mock_library"
    assert entry["title"] == "旧月报"
    assert entry["has_manifest"] is True
    assert scan_history(outputs, profile="mock_library")[0]["name"] == report.name


def test_adopt_keeps_dir_mtime_as_generated_at(tmp_path):
    import os
    from terminator.report_history import adopt_report_dir

    outputs = _make_outputs(tmp_path)
    report = _make_report(outputs, "report_20261126_143107")
    old = 1_700_000_000.0
    os.utime(report, (old, old))

    entry = adopt_report_dir(report, profile="mock_cafe")

    assert entry["generated_at"].startswith("2023-11-1")
    assert entry["generated_at_source"] == "mtime"


def test_adopt_refuses_when_manifest_exists(tmp_path):
    import pytest as _pytest
    from terminator.report_history import adopt_report_dir

    outputs = _make_outputs(tmp_path)
    report = _make_report(outputs, "report_20261212_180000")
    write_manifest(report, profile="mock_cafe", outputs={})

    with _pytest.raises(FileExistsError):
        adopt_report_dir(report, profile="mock_library")

    assert read_manifest(report)["profile"] == "mock_cafe"


def test_adopt_refuses_dir_without_any_format(tmp_path):
    import pytest as _pytest
    from terminator.report_history import adopt_report_dir

    outputs = _make_outputs(tmp_path)
    empty = outputs / "report_20261212_190000"
    empty.mkdir(parents=True)

    with _pytest.raises(ValueError):
        adopt_report_dir(empty, profile="mock_cafe")


def test_adopt_missing_dir_raises(tmp_path):
    import pytest as _pytest
    from terminator.report_history import adopt_report_dir

    with _pytest.raises(FileNotFoundError):
        adopt_report_dir(tmp_path / "nope", profile="mock_cafe")


def test_adopt_only_records_formats_present_on_disk(tmp_path):
    from terminator.report_history import adopt_report_dir

    outputs = _make_outputs(tmp_path)
    report = _make_report(outputs, "report_20261212_200000", ("html",))

    entry = adopt_report_dir(report, profile="mock_gameops")
    assert entry["formats"] == ["html"]
    assert read_manifest(report)["formats"] == ["html"]


def _make_external(tmp_path, name="我的旧报告", formats=("html", "markdown")):
    src = tmp_path / "external" / name
    for fmt in formats:
        sub = src / fmt
        sub.mkdir(parents=True, exist_ok=True)
        (sub / f"{fmt}.txt").write_text(fmt, encoding="utf-8")
    return src


def test_import_copies_files_not_symlinks(tmp_path):
    from terminator.report_history import import_report_dir

    outputs = _make_outputs(tmp_path)
    src = _make_external(tmp_path)

    entry = import_report_dir(src, outputs, profile="mock_library", title="导入的")

    target = outputs / entry["name"]
    assert target.is_dir()
    assert not target.is_symlink()
    for fmt in ("html", "markdown"):
        copied = target / fmt / f"{fmt}.txt"
        assert copied.is_file()
        assert not copied.is_symlink()
        assert copied.read_text(encoding="utf-8") == fmt
    assert (src / "html" / "html.txt").is_file()


def test_import_records_profile_and_source_mtime(tmp_path):
    import os
    from terminator.report_history import import_report_dir

    outputs = _make_outputs(tmp_path)
    src = _make_external(tmp_path)
    old = 1_700_000_000.0
    os.utime(src, (old, old))

    entry = import_report_dir(src, outputs, profile="mock_cafe")

    assert entry["profile"] == "mock_cafe"
    assert entry["generated_at"].startswith("2023-11-1")
    assert entry["generated_at_source"] == "mtime"


def test_import_only_copies_format_dirs(tmp_path):
    from terminator.report_history import import_report_dir

    outputs = _make_outputs(tmp_path)
    src = _make_external(tmp_path)
    (src / "_charts").mkdir()
    (src / "_charts" / "big.png").write_bytes(b"x" * 100)
    (src / ".git").mkdir()
    (src / "notes.txt").write_text("无关文件", encoding="utf-8")

    entry = import_report_dir(src, outputs)

    target = outputs / entry["name"]
    assert not (target / "_charts").exists()
    assert not (target / ".git").exists()
    assert not (target / "notes.txt").exists()
    assert entry["formats"] == ["markdown", "html"]


def test_import_rejects_same_name_by_default(tmp_path):
    from terminator.report_history import import_report_dir

    outputs = _make_outputs(tmp_path)
    src = _make_external(tmp_path)
    first = import_report_dir(src, outputs, profile="mock_library")
    before = (outputs / first["name"] / "html" / "html.txt").read_text(encoding="utf-8")

    with pytest.raises(FileExistsError):
        import_report_dir(src, outputs, profile="mock_cafe")

    assert (outputs / first["name"] / "html" / "html.txt").read_text(encoding="utf-8") == before
    assert read_manifest(outputs / first["name"])["profile"] == "mock_library"


def test_import_rename_on_conflict_adds_suffix(tmp_path):
    from terminator.report_history import import_report_dir

    outputs = _make_outputs(tmp_path)
    src = _make_external(tmp_path)
    first = import_report_dir(src, outputs, profile="mock_library")
    second = import_report_dir(src, outputs, profile="mock_cafe", on_conflict="rename")

    assert second["name"] == f"{first['name']}-2"
    assert read_manifest(outputs / second["name"])["profile"] == "mock_cafe"
    assert read_manifest(outputs / first["name"])["profile"] == "mock_library"


def test_import_failure_leaves_no_partial_report(tmp_path, monkeypatch):
    import shutil as _shutil
    from terminator.report_history import import_report_dir

    outputs = _make_outputs(tmp_path)
    src = _make_external(tmp_path)
    real = _shutil.copytree
    calls = {"n": 0}

    def boom(a, b, **kw):
        calls["n"] += 1
        if calls["n"] == 2:
            raise OSError("磁盘满了")
        return real(a, b, **kw)

    monkeypatch.setattr("terminator.report_history.shutil.copytree", boom)

    with pytest.raises(OSError):
        import_report_dir(src, outputs, profile="mock_library")

    assert [p.name for p in outputs.iterdir()] == []
    assert scan_history(outputs) == []


def test_import_directory_without_formats_is_rejected(tmp_path):
    from terminator.report_history import import_report_dir

    outputs = _make_outputs(tmp_path)
    src = tmp_path / "external" / "空目录"
    src.mkdir(parents=True)

    with pytest.raises(ValueError):
        import_report_dir(src, outputs)


def test_import_missing_source_raises(tmp_path):
    from terminator.report_history import import_report_dir

    with pytest.raises(FileNotFoundError):
        import_report_dir(tmp_path / "nope", _make_outputs(tmp_path))


def test_import_rejects_outputs_itself(tmp_path):
    from terminator.report_history import import_report_dir

    outputs = _make_outputs(tmp_path)
    _make_report(outputs, "report_20261212_120000")

    with pytest.raises(ValueError):
        import_report_dir(outputs, outputs)


def test_import_renames_non_report_prefix(tmp_path):
    from terminator.report_history import import_report_dir

    outputs = _make_outputs(tmp_path)
    src = _make_external(tmp_path, name="我的旧报告")

    entry = import_report_dir(src, outputs, profile="mock_library")

    assert entry["name"].startswith("report_")
    assert scan_history(outputs, profile="mock_library")[0]["name"] == entry["name"]
