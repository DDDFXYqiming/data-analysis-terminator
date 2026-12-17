from __future__ import annotations

from typing import Any

SUPPORTED_FORMATS = (".xlsx", ".xlsm", ".xls", ".csv", ".zip")


def _fills(cells: list[str]) -> int:
    return sum(1 for c in cells if str(c).strip())


def _looks_like_header_row(cells: list[str], fields: set[str], *, typical_width: int = 0) -> bool:
    from terminator.api.header_map import normalize

    normalized_fields = {normalize(f) for f in fields}
    hits = sum(1 for cell in cells if normalize(cell) in normalized_fields and normalize(cell))
    if hits >= 2:
        return True

    if typical_width and _fills(cells) >= max(2, typical_width - 1):
        return True
    return False


def diagnose(
    *,
    filename: str,
    headers: list[str],
    sample_rows: list[list[str]],
    sheet_names: list[str],
    active_sheet: str | None,
    data: dict[str, Any],
) -> dict[str, Any]:
    """给一份待导入文件做结构性体检。

    返回 `{"problems": [...], "format": {...}}`。

    每条 problem：

        {
          "kind": "empty_file" | "header_only" | "wrong_sheet"
                  | "header_row_offset" | "no_header",
          "severity": "blocking" | "warning",
          "message": "...",   # 哪里不对
          "fix": "...",       # 怎么改
        }
    """
    problems: list[dict[str, Any]] = []
    lowered = filename.lower()
    if not lowered.endswith(SUPPORTED_FORMATS):
        problems.append(
            {
                "kind": "unsupported_format",
                "severity": "blocking",
                "message": f"不支持的文件格式：{filename}",
                "fix": f"另存为 {'、'.join(SUPPORTED_FORMATS)} 之一再导入；CSV 需 UTF-8 编码",
            }
        )
        return {"problems": problems, "format": {"supported": False}}

    fields = {str(k) for k in (data.get("field_types") or {})}
    required = [str(x) for x in (data.get("required_fields") or [])]

    if not headers:
        problems.append(
            {
                "kind": "empty_file",
                "severity": "blocking",
                "message": "这个文件里读不到任何表头",
                "fix": (
                    "检查是不是存成了空工作簿；如果数据在别的工作表里，"
                    "把那一页设为第一个工作表，或在 Excel 里把它移到最前"
                ),
            }
        )
        return {"problems": problems, "format": {"supported": True}}

    has_any_sample = any(any(str(v).strip() for v in row) for row in sample_rows)

    if not has_any_sample:
        problems.append(
            {
                "kind": "header_only",
                "severity": "blocking",
                "message": "文件只有表头，没有数据行",
                "fix": "补上数据行再导入；如果要先建方案，可以只选字段、稍后再导入",
            }
        )

    DATA_SHEET_WORDS = ("数据", "明细", "记录", "明细表", "data", "Data", "DATA")

    def _looks_like_data_sheet(name: str) -> bool:
        return any(word in name for word in DATA_SHEET_WORDS)

    if len(sheet_names) > 1 and active_sheet == sheet_names[0]:
        others = [s for s in sheet_names[1:]]
        active_looks_data = _looks_like_data_sheet(active_sheet or "")
        suspects = [s for s in others if _looks_like_data_sheet(s)]
        if not active_looks_data and suspects:
            problems.append(
                {
                    "kind": "wrong_sheet",
                    "severity": "warning",
                    "message": (
                        f"读的是「{active_sheet}」，但这个文件还有 {len(others)} 个工作表，"
                        f"其中「{'、'.join(suspects)}」看起来才是数据页"
                    ),
                    "fix": "在 Excel 里把数据页移到最前面再上传，或把它单独存成一个文件",
                }
            )

    if sample_rows and fields:
        typical_width = max(
            [_fills(headers)] + [_fills([str(v) for v in row]) for row in sample_rows]
        )
        if _fills(headers) < max(2, typical_width - 1):
            for offset, row in enumerate(sample_rows[:5], start=2):
                cells = [str(v) for v in row]
                if _looks_like_header_row(cells, fields, typical_width=typical_width):
                    problems.append(
                        {
                            "kind": "header_row_offset",
                            "severity": "warning",
                            "message": (
                                f"第 1 行不像表头（只有 {_fills(headers)} 格有值，整表有 {typical_width} 列），"
                                f"第 {offset} 行才像"
                            ),
                            "fix": (
                                f"把第 {offset} 行以上的标题/说明/空行删掉，让真正的表头落在第 1 行，"
                                "或者用「跳过前 N 行」的方式另存一份"
                            ),
                        }
                    )
                    break

    blank = [i for i, h in enumerate(headers) if not str(h).strip()]
    if blank:
        problems.append(
            {
                "kind": "blank_header",
                "severity": "warning",
                "message": f"有 {len(blank)} 列没有列名（第 {'、'.join(str(i + 1) for i in blank[:5])} 列）",
                "fix": "给这些列补上列名，或删掉这两列；没列名的列不会被导入",
            }
        )

    if required:
        from terminator.api.header_map import suggest

        mapping = suggest(headers, data, sample_rows)
        missing = [mapping["fieldLabels"].get(f, f) for f in mapping["missingRequired"]]
        if missing:
            problems.append(
                {
                    "kind": "missing_required",
                    "severity": "blocking",
                    "message": f"这个文件里没有对应字段的列：{'、'.join(missing)}",
                    "fix": "在下面的映射表里把列指过去；文件里真的没有的话，补上这一列再导",
                }
            )

    return {
        "problems": problems,
        "format": {
            "supported": True,
            "extensions": list(SUPPORTED_FORMATS),
            "sheetCount": len(sheet_names),
            "activeSheet": active_sheet,
            "rowSampleCount": len(sample_rows),
        },
    }
