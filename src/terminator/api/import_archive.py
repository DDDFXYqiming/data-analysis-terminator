"""把一次上传的 ZIP 转成按表头对齐的临时记录流；绝不按成员路径落盘。"""

from __future__ import annotations

import csv
import hashlib
import html
import io
import multiprocessing
import os
import re
import secrets
import shutil
import stat
import sys
import threading
from collections import defaultdict, deque
from collections.abc import Iterator
from concurrent.futures import ProcessPoolExecutor
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from tempfile import SpooledTemporaryFile, TemporaryDirectory, TemporaryFile
from typing import Any, BinaryIO, TextIO
from zipfile import BadZipFile, ZipFile, ZipInfo

from openpyxl import load_workbook

from terminator.api.header_map import apply, normalize, suggest
from terminator.data.excel_loader import ARCHIVE_PARTS, ReviewedParts
from terminator.data.field_pool import ReviewedRows
from terminator.data.import_history import ImportHistory
from terminator.data.plain_sheet import worksheet_values

UPLOAD_MIB = 512
EXPANDED_MIB = 1024
MAX_ENTRIES = 1000
MAX_COLUMNS = 1024
MAX_HEADER = 256
MAX_UNPACKED_XLSX = 8 * 1024**3
MAX_SHEET = 1024**3
MAX_XLSX_PART = 512 * 1024**2
MAX_OUTPUT = 4 * 1024**3
PART_ROWS = 10_000
PART_BYTES = 8 * 1024**2
TTL_SECONDS = 600
MAX_PENDING = 4
_PARALLEL_BYTES = 8 * 1024**2
_WORKERS = min(5, max(1, (os.cpu_count() or 1) // 2))
_decode_slot = threading.BoundedSemaphore(1)


class ArchiveLimit(ValueError):
    """不能当作单个坏表跳过的整包限制。"""


class BadTable(ValueError):
    """只向前端传递受控的诊断，不带解析器内部信息或数据行。"""


def _skip(info: ZipInfo) -> str:
    name = info.filename.replace("\\", "/")
    path = PurePosixPath(name)
    if info.is_dir() or name.endswith("/"):
        return "目录"
    if path.is_absolute() or ".." in path.parts or ":" in name or stat.S_ISLNK(info.external_attr >> 16):
        return "不安全的文件路径或链接"
    if "__MACOSX" in path.parts or path.name.startswith(("~$", ".", "~")):
        return "系统或临时文件"
    if path.suffix.lower() not in (".xlsx", ".csv"):
        return "非 XLSX / CSV 文件"
    return ""


def _header(value: Any) -> str:
    return (
        re.sub(
            r"&#(?:[xX][0-9a-fA-F]{1,6}|\d{1,7});",
            lambda m: html.unescape(m[0]),
            str(value if value is not None else ""),
        )
        .strip()
        .lstrip("\ufeff")
    )


class ColumnNames:
    """只有方案内唯一的字段名/别名才可跨语言合并，未知列不猜译。"""

    def __init__(self, data: dict[str, Any]):
        self.names: dict[str, set[str]] = defaultdict(set)
        for field in data.get("field_types") or {}:
            self.names[normalize(field)].add(field)
        for alias, field in (data.get("field_aliases") or {}).items():
            if field:
                self.names[normalize(alias)].add(field)

    def keys(self, headers: list[str]) -> list[tuple[str, str]]:
        if not headers or len(headers) > MAX_COLUMNS:
            raise BadTable(f"表头为空或超过 {MAX_COLUMNS} 列")
        keys = []
        for h in headers:
            if not h or "\x00" in h or len(h) > MAX_HEADER:
                raise BadTable(f"列名为空、无效或超过 {MAX_HEADER} 字符")
            candidates = self.names.get(normalize(h), set())
            if len(candidates) > 1:
                raise BadTable(f"列名「{h}」对应多个方案字段，请先核对别名")
            keys.append(("field", next(iter(candidates))) if candidates else ("source", h))
        if len(set(keys)) != len(keys):
            raise BadTable("有重名列或多列对应同一字段，请先核对表头")
        return keys


@dataclass
class _Budget:
    remaining: int = MAX_UNPACKED_XLSX

    def check_excel(self, stream: BinaryIO) -> None:
        with ZipFile(stream) as book:
            if len(book.infolist()) > 4096:
                raise ArchiveLimit("XLSX 内部条目过多，请拆分后导入")
            for item in book.infolist():
                self.remaining -= item.file_size
                is_sheet = re.fullmatch(r"xl/worksheets/sheet[0-9]+[.]xml", item.filename)
                limit = MAX_SHEET if is_sheet else MAX_XLSX_PART
                if self.remaining < 0 or item.file_size > limit:
                    raise ArchiveLimit("XLSX 内部解压量超限（工作表 1 GiB，其他单项 512 MiB，合计 8 GiB）")
        stream.seek(0)


def _copy_book(member, dest, info, history):
    if not history or info.filename in history.members:
        shutil.copyfileobj(member, dest, length=1024**2)
        return
    key = hashlib.sha256()
    for chunk in iter(lambda: member.read(1024**2), b""):
        key.update(chunk)
        dest.write(chunk)
    history.members[info.filename] = {"sha": key.hexdigest()}


@contextmanager
def _rows(archive: ZipFile, info: ZipInfo, data: dict[str, Any], budget: _Budget, history=None):
    with archive.open(info) as member:
        if info.filename.lower().endswith(".csv"):
            with io.TextIOWrapper(member, encoding="utf-8-sig", newline="") as stream:
                yield csv.reader(stream, strict=True)
            return
        with SpooledTemporaryFile(max_size=8 * 1024**2) as source:
            _copy_book(member, source, info, history)
            budget.check_excel(source)
            with _excel_rows(source, data.get("sheet_name")) as rows:
                yield rows


@contextmanager
def _excel_rows(source, sheet_name):
    book = load_workbook(source, read_only=True, data_only=True, keep_links=False)
    try:
        selected = sheet_name or 0
        sheet = book.worksheets[selected] if isinstance(selected, int) else book[selected]
        sheet.reset_dimensions()
        yield worksheet_values(sheet)
    finally:
        book.close()


@dataclass
class Archive:
    stream: TextIO
    headers: list[str]
    samples: list[list[str]]
    summary: dict[str, Any]

    history: ImportHistory | None = None
    original: BinaryIO | None = None

    def close(self):
        self.stream.close()
        if self.original:
            self.original.close()

    def reusable_rows(self, mapping, recreate):
        if self.history and self.history.reused and not recreate and mapping == self.history.previous["mapping"]:
            return self.history.reused
        return 0

    @property
    def pending_rows(self):
        return self.summary["rows"] - (self.history.reused if self.history else 0)

    def for_import(self, stack, data, mapping, recreate):
        if not self.history or not self.history.reused or self.reusable_rows(mapping, recreate):
            return self
        self.original.seek(0)
        history = None if recreate else ImportHistory(self.history.path, self.history.binding, None)
        full = read_archive(self.original, data, history=history)
        stack.callback(full.close)
        return full

    def write_parts(
        self, directory: Path, data: dict[str, Any], mapping: dict[str, str] | None, *,
        direct: bool = False, exact_selected: bool = False,
    ) -> dict[str, Any]:
        """只写用户选中的列。所有分片作为一批交给原适配器与原重建事务。"""
        if mapping is None:
            mapping = {r["source"]: r["target"] for r in suggest(self.headers, data)["rows"]}
        if set(mapping) != set(self.headers):
            raise ValueError("表头与预检不一致，请重新检查映射")
        apply(mapping, self.headers, data)
        columns = [(i, mapping[h] if data.get("field_types") else h) for i, h in enumerate(self.headers)]
        selected = [(i, name) for i, name in columns if name]
        fields = [name for _, name in selected]
        if not selected or set(data.get("required_fields") or []) - set(fields):
            raise ValueError("没有选中可导入的列或缺少必填字段")
        if len(fields) != len(set(fields)):
            raise ValueError("多个表头对应同一字段")
        for entry in self.summary["files"]:
            if entry["status"] != "partial":
                continue
            absent = [self.headers[i] for i, _ in selected if self.headers[i] in entry["missing"]]
            if exact_selected and absent:
                names = "、".join(absent[:8]) + ("等" if len(absent) > 8 else "")
                raise ValueError(f"「{entry['name']}」缺少合并所选列：{names}，本批未写入。请补齐表头或调整所选列")
            if len(absent) == len(selected):
                raise ValueError(f"「{entry['name']}」与选中字段没有交集，请调整映射或移除该文件")
        total = self.pending_rows
        nonempty = set(data.get("no_empty_fields") or [])
        self.stream.seek(0)
        if direct and data.get("adapter") in ("field_pool", "excel") and len(fields) == len(self.headers) and not nonempty:
            return {"_archive_batch": True, "_reviewed_rows": ReviewedRows(self.stream, fields, total)}
        reader = csv.reader(self.stream, strict=True)
        written = 0
        part = 0
        while written < total:
            with (directory / f"part-{part:08d}.csv").open("w", encoding="utf-8", newline="") as output:
                writer = csv.writer(output)
                writer.writerow(fields)
                for _ in range(PART_ROWS):
                    values = next(reader)
                    row = [values[i] for i, _ in selected]
                    if not any(v.strip() for v in row):
                        raise ValueError(f"合并后的第 {written + 1} 条记录没有选中列的值，请核对映射")
                    for name, value in zip(fields, row, strict=True):
                        if name in nonempty and not value.strip():
                            raise ValueError(f"「{name}」不允许为空，请检查缺列清单与原表")
                    writer.writerow(row)
                    written += 1
                    if written == total or output.buffer.tell() >= PART_BYTES:
                        break
            part += 1
        return {
            "field_aliases": {name: name for name in fields},
            "input_glob": ARCHIVE_PARTS,
            "_archive_batch": True,
            "_reviewed_parts": ReviewedParts(written),
        }


def _add_table(result: Archive, raw_rows: Iterator, names: ColumnNames) -> dict[str, Any]:
    headers = [_header(h) for h in next(raw_rows, [])]
    keys = names.keys(headers)
    baseline = result.headers or headers
    expected = names.keys(baseline)
    lookup = {key: i for i, key in enumerate(keys)}
    positions = [lookup.get(key) for key in expected]
    if all(i is None for i in positions):
        raise BadTable("与基准表没有同名列；中英文写法请先核对方案别名")
    missing = [h for h, i in zip(baseline, positions, strict=True) if i is None]
    wanted = set(expected)
    extra = [h for h, key in zip(headers, keys, strict=True) if key not in wanted]
    writer = csv.writer(result.stream)
    count = 0
    samples = []
    aligned = positions == list(range(len(headers)))
    cell_limit = csv.field_size_limit()
    for values in raw_rows:
        if not any(v is not None and str(v).strip() for v in values):
            continue
        if len(values) > len(headers) and any(v not in ("", None) for v in values[len(headers) :]):
            raise BadTable("数据行有未命名的多余列，请核对表头")
        row = values if aligned and len(values) == len(headers) and all(type(v) is str for v in values) else [
            str(values[i]) if i is not None and i < len(values) and values[i] is not None else ""
            for i in positions
        ]
        combined = "".join(row)
        if "\x00" in combined or (len(combined) > cell_limit and any(len(v) > cell_limit for v in row)):
            raise BadTable("有无效或过长的数据单元格")
        if not aligned and not any(v.strip() for v in row):
            raise BadTable("有数据行只在被丢弃的列中有值，无法安全合并")
        if len(combined) > 2 * 1024**2:
            raise ArchiveLimit("表格单行内容过长，请拆分后导入")
        if len(samples) < 5:
            samples.append([v[:200] for v in row])
        writer.writerow(row)
        count += 1
        if count % 32 == 0 and result.stream.tell() > MAX_OUTPUT:
            raise ArchiveLimit("合并结果超过 4 GiB，请检查重复文件或无关数据")
    if not count:
        raise BadTable("只有表头，没有数据行")
    if result.stream.tell() > MAX_OUTPUT:
        raise ArchiveLimit("合并结果超过 4 GiB，请检查重复文件或无关数据")
    if not result.headers:
        result.headers, result.samples = headers, samples
    return {
        "status": "partial" if missing or extra else "full",
        "missing": missing,
        "extra": extra,
        "rows": count,
    }


def _read_table(result, rows, names):
    try:
        with rows as source:
            return _add_table(result, source, names), ""
    except ArchiveLimit:
        raise
    except BadTable as exc:
        return {}, str(exc)
    except UnicodeDecodeError:
        return {}, "CSV 不是 UTF-8 编码"
    except (OSError, MemoryError):
        raise
    except Exception:
        return {}, "表格损坏、工作表不存在或格式无法读取"


def _decode(source, sheet_name, headers, names):
    try:
        with source.with_suffix(".csv").open("w", encoding="utf-8", newline="") as output:
            return _read_table(Archive(output, headers, [], {}), _excel_rows(source, sheet_name), names)
    finally:
        source.unlink(missing_ok=True)


def _scan(archive: ZipFile, data: dict[str, Any], result: Archive) -> None:
    entries = archive.infolist()
    if len(entries) > MAX_ENTRIES or sum(e.file_size for e in entries) > EXPANDED_MIB * 1024**2:
        raise ArchiveLimit(f"ZIP 最多 {MAX_ENTRIES} 个条目，解压后合计不超过 {EXPANDED_MIB} MiB")
    if any(len(e.filename) > 1024 for e in entries):
        raise ArchiveLimit("ZIP 内文件名过长，请缩短路径后重试")
    if any(e.flag_bits & 1 for e in entries):
        raise ValueError("ZIP 已加密，请先解密后重新上传")
    names = ColumnNames(data)
    budget = _Budget()
    summary = result.summary
    summary["entries"] = len(entries)
    ordered = sorted(entries, key=lambda item: item.filename.replace("\\", "/"))
    seen = set()
    for info in ordered:
        if not _skip(info):
            path = str(PurePosixPath(info.filename.replace("\\", "/")))
            if path in seen:
                raise ValueError(f"ZIP 内有重复的表格路径「{path}」，请先重命名")
            seen.add(path)

    history = result.history
    reused = {}
    if history:
        for info in ordered:
            if _skip(info) or (not history.previous and info.filename.lower().endswith(".xlsx")):
                continue
            key = hashlib.sha256()
            with archive.open(info) as file:
                for chunk in iter(lambda: file.read(1024**2), b""):
                    key.update(chunk)
            history.members[info.filename] = {"sha": key.hexdigest()}
        old = history.previous.get("members", {})
        names_now = list(history.members)
        if (old and names_now and names_now[0] == next(iter(old))
                and (not data.get("identity_fields") or names_now[:len(old)] == list(old))
                and all(history.members.get(k, {}).get("sha") == v["sha"] for k, v in old.items())):
            reused = old
        else:
            history.ids.clear()

    def record(info, reason, details):
        entry = {"name": info.filename, "status": "skipped", **details}
        if reason:
            entry["reason"] = reason
        elif not summary.get("baseline"):
            summary["baseline"] = info.filename
        summary["files"].append(entry)
        summary[entry["status"]] += 1
        summary["rows"] += entry.get("rows", 0)
        if history and not reason:
            history.members[info.filename]["rows"] = entry["rows"]

    def merge():
        info, job, path = pending.popleft()
        details, reason = job.result()
        if not reason:
            if result.stream.tell() + path.stat().st_size > MAX_OUTPUT:
                raise ArchiveLimit("合并结果超过 4 GiB，请检查重复文件或无关数据")
            result.stream.flush()
            with path.open("rb") as source:
                shutil.copyfileobj(source, result.stream.buffer, 1024**2)
        path.unlink(missing_ok=True)
        record(info, reason, details)

    parallel = (_WORKERS > 1 and not multiprocessing.current_process().daemon and not getattr(sys, "frozen", False)
                and sum(i.file_size for i in ordered if i.filename.lower().endswith(".xlsx")) >= _PARALLEL_BYTES)
    pending = deque()
    with ExitStack() as stack:
        pool = None
        for ordinal, info in enumerate(ordered):
            reason = _skip(info)
            if not reason:
                summary["tables"] += 1
            if not reason and info.filename in reused:
                while pending:
                    merge()
                if not result.headers:
                    from itertools import islice
                    with _rows(archive, info, data, budget) as rows:
                        result.headers = [_header(h) for h in next(rows)]
                        filled = (row for row in rows if any(v is not None and str(v).strip() for v in row))
                        for row in islice(filled, 5):
                            sample = [str(v if v is not None else "")[:200] for v in row[:len(result.headers)]]
                            result.samples.append(sample + [""] * (len(result.headers) - len(sample)))
                    if result.headers != history.previous["headers"]:
                        raise ValueError("历史表头与本批不一致，请重新预检")
                elif info.filename.lower().endswith(".xlsx"):
                    with archive.open(info) as member, SpooledTemporaryFile(max_size=8 * 1024**2) as book:
                        shutil.copyfileobj(member, book, 1024**2)
                        budget.check_excel(book)
                rows = reused[info.filename]["rows"]
                history.reused += rows
                record(info, "", {"rows": rows, "status": "full", "missing": [], "extra": []})
                continue
            if parallel and result.headers and not reason and info.filename.lower().endswith(".xlsx"):
                if pool is None:
                    stack.enter_context(_decode_slot)
                    folder = Path(stack.enter_context(TemporaryDirectory(prefix="dat_xlsx_")))
                    pool = stack.enter_context(ProcessPoolExecutor(
                        max_workers=_WORKERS, mp_context=multiprocessing.get_context("spawn")
                    ))
                while pending and (pending[0][1].done() or len(pending) >= 3 * _WORKERS):
                    merge()
                source = folder / f"{ordinal}.xlsx"
                try:
                    with archive.open(info) as member, source.open("w+b") as stream:
                        _copy_book(member, stream, info, history)
                        stream.seek(0)
                        budget.check_excel(stream)
                except (BadZipFile, NotImplementedError, RuntimeError):
                    reason = "表格损坏、工作表不存在或格式无法读取"
                if not reason:
                    job = pool.submit(_decode, source, data.get("sheet_name"), result.headers, names)
                    pending.append((info, job, source.with_suffix(".csv")))
                    continue
            while pending:
                merge()
            details = {}
            if not reason:
                offset = result.stream.tell()
                details, reason = _read_table(result, _rows(archive, info, data, budget, history), names)
                if reason:
                    result.stream.seek(offset)
                    result.stream.truncate()
            record(info, reason, details)
        while pending:
            merge()
    if history:
        # XLSX digests can arrive during decoding, after CSV digests have been
        # recorded. Publish the actual merge order, not digest completion order.
        history.members = {info.filename: history.members[info.filename] for info in ordered
                           if info.filename in history.members}
    if not result.headers:
        first = next(
            (e["reason"] for e in summary["files"] if e["name"].lower().endswith((".xlsx", ".csv"))), ""
        )
        raise ValueError("ZIP 内没有可合并的有效 XLSX / CSV 表格" + (f"：{first}" if first else ""))


def read_archive(source: BinaryIO, data: dict[str, Any], *, history: ImportHistory | None = None) -> Archive:
    stream = TemporaryFile(mode="w+", encoding="utf-8", newline="")
    result = Archive(
        stream, [], [], {"tables": 0, "full": 0, "partial": 0, "skipped": 0, "rows": 0, "files": []}
    )
    result.history = history
    try:
        try:
            with ZipFile(source) as archive:
                _scan(archive, data, result)
            if history and history.reused:
                result.original = TemporaryFile()
                source.seek(0)
                shutil.copyfileobj(source, result.original, 1024**2)
                result.original.seek(0)
        except (BadZipFile, UnicodeDecodeError, NotImplementedError) as exc:
            raise ValueError("ZIP 损坏或压缩格式不受支持，请重新打包") from exc
        return result
    except Exception:
        result.close()
        raise


class ArchiveStore:
    """单机服务的短期预检票据。裸数据只在匿名临时文件；不进入操作数据库。"""

    def __init__(self):
        self._lock = threading.Lock()
        self._pending: dict[str, tuple[tuple[str, ...], Archive, threading.Timer]] = {}

    def save(self, binding: tuple[str, ...], archive: Archive) -> str:
        token = secrets.token_hex(24)
        timer = threading.Timer(TTL_SECONDS, self.discard, args=(token,))
        timer.daemon = True
        with self._lock:
            if len(self._pending) >= MAX_PENDING:
                archive.close()
                raise ValueError("待确认的 ZIP 过多，请先关闭其他导入窗口或稍后重试")
            self._pending[token] = (binding, archive, timer)
            timer.start()
        return token

    def discard(self, token: str) -> None:
        with self._lock:
            stored = self._pending.pop(token, None)
        if stored:
            stored[2].cancel()
            stored[1].close()

    def get(self, token: str, binding: tuple[str, ...], *, take: bool = False) -> Archive:
        with self._lock:
            stored = self._pending.get(token)
            if not stored or stored[0] != binding:
                raise ValueError("ZIP 预检已失效或与当前方案不一致，请重新选择压缩包")
            if take:
                self._pending.pop(token)
                stored[2].cancel()
            return stored[1]
