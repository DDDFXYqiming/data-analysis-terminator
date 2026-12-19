"""Inspect only an explicitly uploaded historical worklist; never store the file."""
from __future__ import annotations

from csv import Error as CsvError, reader
from io import BytesIO, StringIO
import re
from zipfile import BadZipFile, ZipFile

from fastapi import APIRouter, File, Form, HTTPException, UploadFile
from lxml import etree
from openpyxl import load_workbook
from openpyxl.utils.cell import column_index_from_string
from pydantic import BaseModel

from terminator.analysis.metrics.standalone.history_list import MAX_ROWS

UPLOAD_LIMIT = 2 * 1024**2
MAX_COLUMNS = 32
MAX_CELL = 800
MAX_SHEETS = 20


class HistoryListPreview(BaseModel):
    sheets: list[str]
    sheet: str
    headers: list[str]
    rows: list[list[str]]
    issue: str = ""


def _cells(records, *, csv: bool = False):
    headers = None
    rows = []
    for record in records:
        if any(getattr(cell, "data_type", None) == "f" for cell in record):
            raise ValueError("请先将公式转成值或导出 CSV，再选择历史清单")
        values = [getattr(cell, "value", cell) for cell in record]
        fields = [str(value).strip() if value is not None else "" for value in values]
        if headers is None:
            while fields and not fields[-1]:
                fields.pop()
            if (not fields or len(fields) > MAX_COLUMNS or len(fields) != len(set(fields)) or
                    any(not value or len(value) > 80 or not value.isprintable() for value in fields)):
                raise ValueError("第一行须有 1–32 个非空、不重名的表头，每个不超过 80 字")
            headers = fields
            continue
        if not any(fields):
            continue
        if any(fields[len(headers):]) or (csv and len(fields) != len(headers)):
            raise ValueError("清单中的数据列和表头不一致")
        if len(rows) >= MAX_ROWS or any(len(field) > MAX_CELL for field in fields):
            raise ValueError(f"历史清单支持 {MAX_ROWS} 行以内，每格不超过 {MAX_CELL} 字")
        rows.append((fields + [""] * len(headers))[:len(headers)])
    if headers is None:
        raise ValueError("空文件无法确认表头；如无历史事项请使用只有表头的清单")
    return headers, rows


def _bounded_excel(raw: bytes) -> set[str]:
    overflow = set()
    with ZipFile(BytesIO(raw)) as archive:
        members = archive.infolist()
        if (len(members) > 180 or sum(m.file_size for m in members) > 8 * 1024**2 or
                len({m.filename for m in members}) != len(members) or any(m.flag_bits & 1 for m in members)):
            raise ValueError("工作簿结构过大、部件重名或已加密")
        # openpyxl reads package relationships and shared strings too. Constrain
        # every XML part before passing the same bytes to the established parser.
        for part in members:
            if part.filename.lower().endswith((".xml", ".rels")):
                root = etree.fromstring(archive.read(part), etree.XMLParser(
                    resolve_entities=False, load_dtd=False, no_network=True))
                if root.getroottree().docinfo.doctype:
                    raise ValueError("不支持包含自定义 DTD 的工作簿")
                sheet_ns = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
                if root.tag != sheet_ns + "worksheet":
                    continue
                for cell in root.iter(sheet_ns + "c"):
                    ref = re.fullmatch(r"([A-Z]{1,3})([1-9][0-9]{0,6})", cell.get("r", ""))
                    populated = any(item.tag == sheet_ns + "f" or
                                    item.tag == sheet_ns + "is" or
                                    item.tag == sheet_ns + "v" and item.text not in (None, "")
                                    for item in cell)
                    if populated and (ref is None or int(ref[2]) > MAX_ROWS + 1 or
                                      column_index_from_string(ref[1]) > MAX_COLUMNS):
                        overflow.add(part.filename)
                        break
    return overflow


def inspect_history_list(raw: bytes, filename: str, selected: str = "") -> HistoryListPreview:
    if not raw or len(raw) > UPLOAD_LIMIT:
        raise ValueError("请选择不超过 2 MiB 的历史清单")
    name = filename.lower()
    if name.endswith(".csv"):
        if selected:
            raise ValueError("CSV 无需选择工作表")
        try:
            headers, rows = _cells(reader(StringIO(raw.decode("utf-8-sig"), newline=""), strict=True), csv=True)
        except (CsvError, UnicodeDecodeError):
            raise ValueError("CSV 必须为合法的 UTF-8 表格（可带 BOM）") from None
        return HistoryListPreview(sheets=[], sheet="", headers=headers, rows=rows)
    if not name.endswith(".xlsx"):
        raise ValueError("请选择 .xlsx 或 UTF-8 CSV 历史清单")
    try:
        overflow = _bounded_excel(raw)
        book = load_workbook(BytesIO(raw), read_only=True, data_only=False, keep_links=False)
        try:
            sheets = [sheet.title for sheet in book.worksheets if sheet.sheet_state == "visible"]
            if not sheets or len(sheets) > MAX_SHEETS:
                raise ValueError("请选择含 1–20 张可见工作表的 .xlsx 文件")
            current = selected or sheets[0]
            if current not in sheets:
                raise ValueError("所选工作表不可用")
            ws = book[current]
            ws.reset_dimensions()
            try:
                if ws._worksheet_path in overflow:
                    raise ValueError(f"历史清单最多 {MAX_ROWS} 行、{MAX_COLUMNS} 列（首行为表头）")
                headers, rows = _cells(ws.iter_rows(max_row=MAX_ROWS + 1, max_col=MAX_COLUMNS + 1))
            except ValueError as exc:
                return HistoryListPreview(sheets=sheets, sheet=current, headers=[], rows=[], issue=str(exc))
        finally:
            book.close()
    except ValueError:
        raise
    except (BadZipFile, etree.XMLSyntaxError, KeyError, TypeError, OSError, RuntimeError, IndexError):
        raise ValueError("无法读取工作簿，请重新保存为普通 .xlsx 文件") from None
    return HistoryListPreview(sheets=sheets, sheet=current, headers=headers, rows=rows)


router = APIRouter()


@router.post("/api/history-list/preview", response_model=HistoryListPreview)
def preview_history_list(file: UploadFile = File(...), sheet: str = Form(default="", max_length=31)):
    try:
        return inspect_history_list(file.file.read(UPLOAD_LIMIT + 1), file.filename or "", sheet)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from None
