from __future__ import annotations

from datetime import date, datetime, time
from pathlib import Path
from zipfile import ZipFile

from fastapi import HTTPException
from typing_extensions import TypedDict


class WorkbookPreview(TypedDict):
    sheets: list[str]
    sheet: int
    rows: list[list[str]]
    moreRows: bool
    moreColumns: bool


def _display(value: object) -> str:
    if value is None:
        return ""
    if isinstance(value, (datetime, date, time)):
        return value.isoformat()
    text = str(value)
    return text if len(text) <= 500 else text[:500] + "…"


def preview_workbook(path: Path, sheet: int) -> WorkbookPreview:
    from openpyxl import load_workbook

    if path.suffix.lower() != ".xlsx":
        raise HTTPException(400, "仅支持预览 XLSX 工作簿")
    if sheet < 0:
        raise HTTPException(400, "工作表序号无效")
    try:
        with ZipFile(path) as archive:
            if sum(entry.file_size for entry in archive.infolist()) > 128 * 1024 * 1024:
                raise HTTPException(413, "工作簿过大，请下载后查看")
        book = load_workbook(path, read_only=True, data_only=True, keep_links=False)
        try:
            visible = [ws for ws in book.worksheets if ws.sheet_state == "visible"]
            if sheet >= len(visible):
                raise HTTPException(404, "找不到可预览的工作表")
            ws = visible[sheet]
            rows: list[list[str]] = []
            wide = (ws.max_column or 0) > 40
            long = (ws.max_row or 0) > 20
            for values in ws.iter_rows(max_row=21, max_col=41, values_only=True):
                if len(rows) == 20:
                    long = long or any(value is not None for value in values)
                    break
                wide = wide or any(v is not None for v in values[40:])
                row = [_display(value) for value in values[:40]]
                while row and not row[-1]:
                    row.pop()
                rows.append(row)
            while rows and not rows[-1]:
                rows.pop()
            return {
                "sheets": [item.title for item in visible], "sheet": sheet, "rows": rows,
                "moreRows": long, "moreColumns": wide,
            }
        finally:
            book.close()
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(422, "无法读取工作簿，请下载原文件检查格式或加密状态") from exc
