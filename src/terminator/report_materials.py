"""Summarize historical evidence without importing or retaining parsed business rows."""

from __future__ import annotations

import csv
import hashlib
import io
import json
import re
from collections.abc import Callable
from datetime import date
from zipfile import ZipFile

from openpyxl import load_workbook
from pydantic import BaseModel

from terminator.api.import_archive import ColumnNames, _header, _skip

MONTH = re.compile(r"(20\d\d)[年./-](0?[1-9]|1[0-2])(?:月|(?=\D|$))")
DATE_COLUMN = {
    "日期",
    "下单日期",
    "下单时间",
    "订单日期",
    "订单时间",
    "业务日期",
    "时间",
    "date",
    "order_date",
    "order_time",
    "order_month",
    "month",
    "月份",
}
MAX_EXPANDED = 32_000_000
MAX_ROWS = 100_000
MAX_CELLS = 2_000_000


def months(text: str) -> list[str]:
    return sorted({f"{y}-{int(m):02}" for y, m in MONTH.findall(text)})


class EvidenceTable(BaseModel):
    name: str
    rows: int
    columns: list[str]
    months: list[str]
    undated: int
    signature: str


def inspect_material(
    name: str, data: bytes, on_row: Callable[[str, list[str], list[str]], None] | None = None,
    *, checkpoint: Callable[[], None] | None = None,
) -> list[EvidenceTable]:
    result: list[EvidenceTable] = []
    cells = 0
    rows = 0
    expanded = MAX_EXPANDED

    def guard(z: ZipFile, max_items: int):
        nonlocal expanded
        if len(z.filelist) > max_items:
            raise ValueError("压缩文件条目过多，请拆分后重试")
        expanded -= sum(i.file_size for i in z.filelist)
        if expanded < 0:
            raise ValueError("展开数据超过 32 MB，请拆分后重试")

    def table(label, source):
        nonlocal cells, rows
        it = iter(source)
        head = [_header(x) for x in next(it, ())]
        while head and not head[-1]:
            head.pop()
        if not head:
            if any(any(x not in (None, "") for x in line) for line in it):
                raise ValueError(f"{label} 首行缺列名")
            return
        ColumnNames({}).keys(head)
        if len(head) > 128:
            raise ValueError("核对材料最多 128 列，请保留必要列")
        date_indexes = [i for i, k in enumerate(head) if k.lower() in DATE_COLUMN]
        present: set[str] = set()
        n = 0
        undated = 0
        digest = hashlib.sha256(json.dumps(head, ensure_ascii=False).encode())
        for line_no, line in enumerate(it):
            if checkpoint and line_no % 512 == 0:
                checkpoint()
            cells += len(line)
            if cells > MAX_CELLS:
                raise ValueError("可读单元格过多，请拆分后重试")
            if not any(x not in (None, "") for x in line):
                continue
            if len(line) > len(head) and any(x not in (None, "") for x in line[len(head) :]):
                raise ValueError(f"{label} 有记录超出表头列数")
            values = [
                "" if x is None else x.isoformat()[:10] if isinstance(x, date) else str(x).strip()
                for x in line[: len(head)]
            ]
            values.extend([""] * (len(head) - len(values)))
            if any(len(v) > 3000 for v in values):
                raise ValueError(f"{label} 有单元格超过 3000 字符")
            candidates = set()
            for i in date_indexes:
                value = values[i]
                if re.match(r"^20\d\d[年./-]", value):
                    found = months(value[:10])
                    if len(found) == 1:
                        candidates.add(found[0])
            present.update(candidates)
            if len(candidates) != 1:
                undated += 1
            digest.update(json.dumps(values, ensure_ascii=False).encode() + b"\n")
            if on_row:
                on_row(label, head, values)
            rows += 1
            n += 1
            if rows > MAX_ROWS:
                raise ValueError("可读记录超过 10 万行，请拆分后重试")
        result.append(
            EvidenceTable(
                name=label,
                rows=n,
                columns=head,
                months=sorted(present),
                undated=undated,
                signature=digest.hexdigest(),
            )
        )

    def scan(label, raw):
        if checkpoint:
            checkpoint()
        if label.lower().endswith(".csv"):
            with io.TextIOWrapper(io.BytesIO(raw), encoding="utf-8-sig", newline="") as stream:
                table(label, csv.reader(stream, strict=True))
        elif label.lower().endswith(".xlsx"):
            with ZipFile(io.BytesIO(raw)) as z:
                guard(z, 4096)
            book = load_workbook(io.BytesIO(raw), read_only=True, data_only=True, keep_links=False)
            try:
                if len(book.worksheets) > 30:
                    raise ValueError("工作表超过 30 张，请拆分后重试")
                for sheet in book.worksheets:
                    sheet.reset_dimensions()
                    table(f"{label} / {sheet.title}", sheet.iter_rows(values_only=True))
            finally:
                book.close()

    if name.lower().endswith(".zip"):
        with ZipFile(io.BytesIO(data)) as z:
            guard(z, 80)
            invalid = [i for i in z.filelist if _skip(i) == "不安全的文件路径或链接"]
            if invalid:
                raise ValueError("压缩包包含不安全的路径或链接")
            files = [i for i in z.filelist if not _skip(i)]
            if len({i.filename for i in files}) != len(files):
                raise ValueError("压缩包内有同名数据文件")
            for i in files:
                scan(i.filename.replace(chr(92), "/"), z.read(i))
    else:
        scan(name, data)
    if not any(t.rows for t in result):
        raise ValueError("未读到数据行，请检查 UTF-8 CSV、XLSX 或分片 ZIP")
    return result
