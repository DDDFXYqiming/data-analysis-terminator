"""Profile-bound version review and publication of explicitly selected business fields."""
from __future__ import annotations

import csv
from io import BytesIO, StringIO
from itertools import islice
from pathlib import Path
from zipfile import BadZipFile

from fastapi import APIRouter, File, Form, HTTPException, UploadFile
from lxml import etree
from openpyxl import load_workbook
from pydantic import BaseModel, ConfigDict, ValidationError

from terminator.api.history_list import MAX_COLUMNS, MAX_SHEETS, UPLOAD_LIMIT, _bounded_excel
from terminator.config.profile import ProfileError, read_profile
from terminator.data import auxiliary_evidence as store


class Selection(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    mode: str
    title: str
    source: str | None = None
    expected: int = 0
    duplicate: str = "reject"
    sheet: str = ""
    header_row: int = 1
    mapping: dict[str, str]
    manual: list[dict] | None = None
    confirmed: bool = False
    complete_receipts: bool = False


def _file_info(file, selected="", header_row=1, mapping=None, mode=None):
    if not 1 <= header_row <= 20:
        raise ValueError("表头行必须在前 20 行")
    if file is None:
        raise ValueError("请选择主动提供的脱敏资料文件")
    filename = (file.filename or "").lower()
    raw = file.file.read(UPLOAD_LIMIT + 1)
    if not raw or len(raw) > UPLOAD_LIMIT:
        raise ValueError("请选择不超过 2 MiB 的脱敏资料文件")

    def consume(records, sheet_names, current, *, excel=False):
        def value(cell):
            if getattr(cell, "data_type", None) in ("f", "e"):
                raise ValueError("选择的业务列不能含公式或错误值，请转成原文字/数值")
            return cell.value if excel else cell
        table = islice(records, header_row-1, None)
        first = next(table, ())
        headers = [(v.strip() if isinstance(v := value(cell), str) else "") for cell in first]
        while headers and not headers[-1]:
            headers.pop()
        if not headers or len(headers) > MAX_COLUMNS or len(headers) != len(set(headers)) or any(
                not h or len(h) > 80 or not h.isprintable() for h in headers):
            raise ValueError("选择的表头须是 1–32 列不重名的短文本")
        info = {"sheets": sheet_names, "sheet": current, "headers": headers}
        if mapping is None:
            return info
        if len(set(mapping.values())) != len(mapping) or not set(mapping.values()) <= set(headers):
            raise ValueError("业务列只能映射到表头中的不同字段")
        positions = {key: headers.index(name) for key, name in mapping.items()}
        rows = []
        for record in table:
            # Ignore unmapped cell values, including private cells and formulas.
            row = {key: value(record[pos]) if pos < len(record) else None for key, pos in positions.items()}
            if not any(v is not None and v != "" for v in row.values()):
                continue
            if len(rows) >= store.MAX_ROWS:
                raise ValueError(f"选择后的资料不能超过 {store.MAX_ROWS} 行")
            if excel and any(row.get(key) is not None and not isinstance(row[key], str)
                             for key in store.spec(mode).keys):
                raise ValueError("Excel 业务键请保存为原文本（编号前导零不能从数字还原）")
            rows.append(row)
        return dict(info, rows=rows)

    if filename.endswith(".csv"):
        if selected:
            raise ValueError("CSV 只有一张表")
        try:
            return consume(csv.reader(StringIO(raw.decode("utf-8-sig"), newline=""), strict=True), [], "")
        except (csv.Error, UnicodeError) as exc:
            raise ValueError("选择合法的 UTF-8 CSV") from exc
    if not filename.endswith(".xlsx"):
        raise ValueError("请选择 .xlsx 或 UTF-8 CSV 文件")
    try:
        oversized = _bounded_excel(raw)
        book = load_workbook(BytesIO(raw), read_only=True, data_only=False, keep_links=False)
        try:
            names = [sheet.title for sheet in book.worksheets if sheet.sheet_state == "visible"]
            current = selected or next(iter(names), "")
            if not 1 <= len(names) <= MAX_SHEETS or current not in names:
                raise ValueError("选择文件中可见的工作表")
            sheet = book[current]
            if sheet._worksheet_path in oversized:
                raise ValueError("选择的工作表超出业务资料行列范围")
            sheet.reset_dimensions()
            return consume(sheet.iter_rows(max_row=store.MAX_ROWS+1, max_col=MAX_COLUMNS+1), names, current,
                           excel=True)
        finally:
            book.close()
    except (BadZipFile, etree.XMLSyntaxError, KeyError, TypeError, OSError, RuntimeError, IndexError):
        raise ValueError("无法读取工作簿，请重新保存为普通 .xlsx 文件") from None


def router(root: Path, invalidate):
    routes = APIRouter(prefix="/api/profiles/{name}/auxiliary-evidence")

    def profile(name):
        base = root.resolve()
        target = base / name
        if target.parent != base or target.resolve() != target or not target.is_dir() or name.startswith("."):
            raise HTTPException(404, "未找到这个方案")
        cfg = read_profile(str(target))
        data = cfg.get("data") or {}
        if data.get("connected_read_only") is True:
            from terminator.api.profile_sources import verify_saved_source

            verify_saved_source(data)
        store.scope(data)
        return target, data

    @routes.get("")
    def inventory(name: str):
        try:
            target, data = profile(name)
            return {"sources": store.inventory(target, data), "schemas": {
                key: {"title": schema.title, "keys": schema.keys, "required": schema.required, "fields": schema.fields}
                for key, schema in store.SCHEMAS.items()
            }, "limit": store.MAX_ROWS}
        except (ProfileError, ValueError) as exc:
            raise HTTPException(400, str(exc)) from None

    @routes.get("/version/{source}/{revision}")
    def rows(name: str, source: str, revision: int, mode: str):
        try:
            target, data = profile(name)
            saved = store.load(target, data, source, revision, mode=mode)
            return {"fields": saved.fields, "rows": saved.rows, "completeReceipts": saved.complete_receipts}
        except (ProfileError, ValueError) as exc:
            raise HTTPException(400, str(exc)) from None

    @routes.post("/headers")
    def headers(name: str, file: UploadFile = File(...), sheet: str = Form("", max_length=31),
                header_row: int = Form(1, ge=1, le=20)):
        try:
            profile(name)
            return _file_info(file, sheet, header_row)
        except (ProfileError, ValueError) as exc:
            raise HTTPException(400, str(exc)) from None

    @routes.post("/version")
    def version(name: str, selection: str = Form(..., max_length=150_000),
                file: UploadFile | None = File(default=None), token: str | None = Form(None, max_length=64)):
        try:
            target, data = profile(name)
            try:
                choice = Selection.model_validate_json(selection)
            except ValidationError:
                raise ValueError("确认资料、版本及选择的业务列") from None
            if not choice.confirmed:
                raise ValueError("请确认只保留选中的脱敏业务列，不使用个人标识或附件原文")
            if file is not None and choice.manual is None:
                rows = _file_info(file, choice.sheet, choice.header_row, choice.mapping, choice.mode)["rows"]
            elif file is None and choice.manual is not None and len(choice.manual) <= 20:
                if any(key != label for key, label in choice.mapping.items()):
                    raise ValueError("手填资料按业务列直接写入")
                rows = choice.manual
            else:
                raise ValueError("请选择上传一份资料，或维护最多 20 行业务资料")
            payload, review = store.prepare(data, mode=choice.mode, title=choice.title, fields=list(choice.mapping),
                                            rows=rows, duplicate=choice.duplicate, source=choice.source,
                                            expected=choice.expected, complete_receipts=choice.complete_receipts)
            review = store.review_replacement(target, data, payload, review)
            if token is None:
                return {"review": review}
            snap = store.publish(target, data, payload, token)
            invalidate(target)
            return {"saved": snap.info()}
        except store.EvidenceChanged as exc:
            raise HTTPException(409, str(exc)) from None
        except (ProfileError, ValueError) as exc:
            raise HTTPException(400, str(exc)) from None

    return routes
