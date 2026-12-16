"""把一次上传的 ZIP 转成按表头对齐的临时记录流；绝不按成员路径落盘。"""

from __future__ import annotations

import csv
import html
import io
import re
import secrets
import shutil
import stat
import threading
from collections import defaultdict
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from tempfile import SpooledTemporaryFile, TemporaryFile
from typing import Any, BinaryIO, TextIO
from zipfile import BadZipFile, ZipFile, ZipInfo

from openpyxl import load_workbook

from terminator.api.header_map import apply, normalize, suggest
from terminator.data.excel_loader import ARCHIVE_PARTS

UPLOAD_MIB = 256
EXPANDED_MIB = 512
MAX_ENTRIES = 1000
MAX_COLUMNS = 1024
MAX_HEADER = 256
MAX_UNPACKED_XLSX = 2 * 1024**3
MAX_OUTPUT = 1024**3
PART_ROWS = 10_000
PART_BYTES = 8 * 1024**2
TTL_SECONDS = 600
MAX_PENDING = 4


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
    # 仅解码表头中的数字实体；绝不对数据单元格做 HTML 反转义。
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
        # XLSX 本身也是 ZIP；不能只限制外层解压量。
        with ZipFile(stream) as book:
            if len(book.infolist()) > 4096:
                raise ArchiveLimit("XLSX 内部条目过多，请拆分后导入")
            for item in book.infolist():
                self.remaining -= item.file_size
                if self.remaining < 0 or item.file_size > 512 * 1024**2:
                    raise ArchiveLimit("XLSX 内部解压量超限（单项 512 MiB，合计 2 GiB）")
        stream.seek(0)


@contextmanager
def _rows(archive: ZipFile, info: ZipInfo, data: dict[str, Any], budget: _Budget):
    with archive.open(info) as member:
        if info.filename.lower().endswith(".csv"):
            with io.TextIOWrapper(member, encoding="utf-8-sig", newline="") as stream:
                yield csv.reader(stream, strict=True)
            return
        with SpooledTemporaryFile(max_size=8 * 1024**2) as source:
            shutil.copyfileobj(member, source, length=1024**2)
            budget.check_excel(source)
            book = load_workbook(source, read_only=True, data_only=True, keep_links=False)
            try:
                selected = data.get("sheet_name") or 0
                sheet = book.worksheets[selected] if isinstance(selected, int) else book[selected]
                sheet.reset_dimensions()
                yield sheet.iter_rows(values_only=True)
            finally:
                book.close()


@dataclass
class Archive:
    stream: TextIO
    headers: list[str]
    samples: list[list[str]]
    summary: dict[str, Any]

    def write_parts(
        self, directory: Path, data: dict[str, Any], mapping: dict[str, str] | None
    ) -> dict[str, Any]:
        """只写用户选中的列。所有分片作为一批交给原适配器与原重建事务。"""
        if mapping is None:
            mapping = {r["source"]: r["target"] for r in suggest(self.headers, data)["rows"]}
        if set(mapping) != set(self.headers):
            raise ValueError("表头与预检不一致，请重新检查映射")
        apply(mapping, self.headers, data)
        # 未建字段池时，沿用普通文件的原表头回填逻辑。
        columns = [(i, mapping[h] if data.get("field_types") else h) for i, h in enumerate(self.headers)]
        selected = [(i, name) for i, name in columns if name]
        fields = [name for _, name in selected]
        if not selected or set(data.get("required_fields") or []) - set(fields):
            raise ValueError("没有选中可导入的列或缺少必填字段")
        if len(fields) != len(set(fields)):
            raise ValueError("多个表头对应同一字段")
        for entry in self.summary["files"]:
            if entry["status"] == "partial" and all(self.headers[i] in entry["missing"] for i, _ in selected):
                raise ValueError(f"「{entry['name']}」与选中字段没有交集，请调整映射或移除该文件")
        nonempty = set(data.get("no_empty_fields") or [])
        self.stream.seek(0)
        reader = csv.reader(self.stream, strict=True)
        written = 0
        part = 0
        while written < self.summary["rows"]:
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
                    if written == self.summary["rows"] or output.buffer.tell() >= PART_BYTES:
                        break
            part += 1
        return {
            "field_aliases": {name: name for name in fields},
            "input_glob": ARCHIVE_PARTS,
            "_archive_batch": True,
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
    for values in raw_rows:
        if not any(v is not None and str(v).strip() for v in values):
            continue
        if len(values) > len(headers) and any(v not in ("", None) for v in values[len(headers) :]):
            raise BadTable("数据行有未命名的多余列，请核对表头")
        row = [
            str(values[i]) if i is not None and i < len(values) and values[i] is not None else ""
            for i in positions
        ]
        if any("\x00" in v or len(v) > csv.field_size_limit() for v in row):
            raise BadTable("有无效或过长的数据单元格")
        if not any(v.strip() for v in row):
            raise BadTable("有数据行只在被丢弃的列中有值，无法安全合并")
        if sum(map(len, row)) > 2 * 1024**2:
            raise ArchiveLimit("表格单行内容过长，请拆分后导入")
        if len(samples) < 5:
            samples.append([v[:200] for v in row])
        writer.writerow(row)
        count += 1
        if count % 32 == 0 and result.stream.tell() > MAX_OUTPUT:
            raise ArchiveLimit("合并结果超过 1 GiB，请拆分后导入")
    if not count:
        raise BadTable("只有表头，没有数据行")
    if result.stream.tell() > MAX_OUTPUT:
        raise ArchiveLimit("合并结果超过 1 GiB，请拆分后导入")
    if not result.headers:
        result.headers, result.samples = headers, samples
    return {
        "status": "partial" if missing or extra else "full",
        "missing": missing,
        "extra": extra,
        "rows": count,
    }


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
    seen: set[str] = set()
    for info in sorted(entries, key=lambda item: item.filename.replace("\\", "/")):
        reason = _skip(info)
        path = str(PurePosixPath(info.filename.replace("\\", "/")))
        if not reason:
            if path in seen:
                raise ValueError(f"ZIP 内有重复的表格路径「{path}」，请先重命名")
            seen.add(path)
        entry: dict[str, Any] = {"name": info.filename, "status": "skipped"}
        if not reason:
            summary["tables"] += 1
            offset = result.stream.tell()
            try:
                with _rows(archive, info, data, budget) as rows:
                    entry.update(_add_table(result, rows, names))
            except ArchiveLimit:
                raise
            except BadTable as exc:
                reason = str(exc)
            except UnicodeDecodeError:
                reason = "CSV 不是 UTF-8 编码"
            except (OSError, MemoryError):
                raise
            except Exception:
                reason = "表格损坏、工作表不存在或格式无法读取"
            if reason:
                # 后段解析失败时整表撤回，绝不把前半截作为成功记录。
                result.stream.seek(offset)
                result.stream.truncate()
            elif not summary.get("baseline"):
                summary["baseline"] = info.filename
        if reason:
            entry["reason"] = reason
        summary["files"].append(entry)
        summary[entry["status"]] += 1
        summary["rows"] += entry.get("rows", 0)
    if not result.headers:
        first = next(
            (e["reason"] for e in summary["files"] if e["name"].lower().endswith((".xlsx", ".csv"))), ""
        )
        raise ValueError("ZIP 内没有可合并的有效 XLSX / CSV 表格" + (f"：{first}" if first else ""))


def read_archive(source: BinaryIO, data: dict[str, Any]) -> Archive:
    stream = TemporaryFile(mode="w+", encoding="utf-8", newline="")
    result = Archive(
        stream, [], [], {"tables": 0, "full": 0, "partial": 0, "skipped": 0, "rows": 0, "files": []}
    )
    try:
        try:
            with ZipFile(source) as archive:
                _scan(archive, data, result)
        except (BadZipFile, UnicodeDecodeError, NotImplementedError) as exc:
            raise ValueError("ZIP 损坏或压缩格式不受支持，请重新打包") from exc
        return result
    except Exception:
        stream.close()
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
                archive.stream.close()
                raise ValueError("待确认的 ZIP 过多，请先关闭其他导入窗口或稍后重试")
            self._pending[token] = (binding, archive, timer)
            timer.start()
        return token

    def discard(self, token: str) -> None:
        with self._lock:
            stored = self._pending.pop(token, None)
        if stored:
            stored[2].cancel()
            stored[1].stream.close()

    def get(self, token: str, binding: tuple[str, ...], *, take: bool = False) -> Archive:
        with self._lock:
            stored = self._pending.get(token)
            if not stored or stored[0] != binding:
                raise ValueError("ZIP 预检已失效或与当前方案不一致，请重新选择压缩包")
            if take:
                self._pending.pop(token)
                stored[2].cancel()
            return stored[1]
