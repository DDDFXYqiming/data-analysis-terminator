from __future__ import annotations

import re
from pathlib import Path
from typing import Any

# 判断「这列像编号」用的名字线索。宁可少判也不错判：错判成编号只会让
# 示例值带上引号，错判成数字会让 `007` 变成 `7` 且无法恢复。
_ID_LIKE = re.compile(r"(?:^|_)(?:id|code|no|num|number)(?:$|_)", re.I)

# 各类型给什么示例。全部是明显的假值，不会与真实业务数据混淆。
_SAMPLE_BY_TYPE = {
    "datetime": "2026-01-01 09:00:00",
    "date": "2026-01-01",
    "number": 123,
    "float": 12.5,
    "integer": 12,
    "empty": "",
    "text": "示例文本",
    "string": "示例文本",
    "keyword": "示例文本",
}

# 各类型的中文说明，写进批注。
_NOTE_BY_TYPE = {
    "datetime": "日期时间，例：2026-01-01 09:00:00",
    "date": "日期，例：2026-01-01",
    "number": "数值，可含小数，不要带千分位",
    "float": "浮点数，可含小数",
    "integer": "整数，不含小数",
    "empty": "可留空",
    "text": "文本",
    "string": "文本",
    "keyword": "文本（按整值分组统计）",
}


def template_columns(data: dict[str, Any]) -> list[dict[str, Any]]:
    """算出模板要出哪些列，按定义顺序。

    顺序取 `field_types` 的插入顺序（YAML 保序），它通常就是原始表的列序；
    再补上只在 `required_fields` 里出现的列（后面的排在最后）。

    特意**不**排除派生列（如 `loan_month`）：它们是导入侧会读的列，
    缺了整份数据就少一维。只在指标里算出来的列本来就不在 `field_types`，
    自然不会出现。
    """
    aliases = data.get("field_aliases") or {}
    types = data.get("field_types") or {}
    required = list(data.get("required_fields") or [])

    # 反向：内部字段名 -> 原始表头。别名表是「表头 -> 字段名」。
    header_of = {}
    for header, name in aliases.items():
        if isinstance(name, str) and name and name not in header_of:
            header_of[name] = header

    order: list[str] = []
    for name in list(types) + required:
        if isinstance(name, str) and name and name not in order:
            order.append(name)

    columns = []
    for name in order:
        type_name = str(types.get(name) or "").lower()
        header = header_of.get(name, name)
        sample = _SAMPLE_BY_TYPE.get(type_name, "")
        note = _NOTE_BY_TYPE.get(type_name, "类型未声明（按原值导入）")
        if name in required:
            note = "【必填】" + note
        columns.append(
            {
                "field": name,
                "header": header,
                "type": type_name,
                "required": name in required,
                "sample": sample,
                "note": note,
                # 只有「像编号的文本列」需要文本格式，其余交给 Excel 自己判断。
                "as_text": type_name in {"keyword", "string", "text", "empty"} and bool(_ID_LIKE.search(name)),
            }
        )
    return columns


def build_template(profile_data: dict[str, Any], *, title: str = "") -> bytes:
    """生成填报表模板的 xlsx 字节。

    两个 sheet：
    - 第 1 个是**数据表**，只有表头（数据区全空）。导入读的是它，所以
      它必须排第一、表头必须只在第 1 行。
    - 第 2 个是**填写说明**，列出每列的必填/类型/示例。它不会被导入
      （`load_excel_files` 读 `sheet_name or 0`）。
    """
    from io import BytesIO

    from openpyxl import Workbook
    from openpyxl.comments import Comment
    from openpyxl.styles import Alignment, Font, PatternFill

    from terminator.data.importer import _FIELD_TYPE_MAP

    columns = template_columns(profile_data)
    if not columns:
        raise ValueError("这个档案还没有字段定义，无法导出模板")

    book = Workbook()
    sheet = book.active
    assert sheet is not None
    sheet.title = "数据"

    head_font = Font(bold=True)
    head_fill = PatternFill("solid", fgColor="F2F2F2")
    for idx, col in enumerate(columns, 1):
        cell = sheet.cell(row=1, column=idx, value=col["header"])
        cell.font = head_font
        cell.fill = head_fill
        cell.alignment = Alignment(vertical="center")
        # 说明写进批注，不占数据行 —— 否则多一行就多一条假记录。
        cell.comment = Comment(col["note"], "terminator")
        # 列宽按表头长度给个下限，别让中文表头挤成一团。
        dim = sheet.column_dimensions[cell.column_letter]
        dim.width = max(12, len(str(col["header"])) * 2 + 4)
        if col["as_text"]:
            dim.number_format = "@"

    # 说明页：只给人看，导入不读它。
    guide = book.create_sheet("填写说明")
    guide.append(["字段", "表头（照抄）", "类型", "必填", "示例", "说明"])
    for cell in guide[1]:
        cell.font = head_font
        cell.fill = head_fill
    for col in columns:
        guide.append(
            [
                col["field"],
                col["header"],
                # 没声明类型就写「未声明」，别拿 "text" 冒充。
                _FIELD_TYPE_MAP.get(col["type"], col["type"] or "未声明"),
                "是" if col["required"] else "否",
                col["sample"],
                col["note"],
            ]
        )
    for letter, width in (("A", 22), ("B", 22), ("C", 12), ("D", 8), ("E", 22), ("F", 40)):
        guide.column_dimensions[letter].width = width
    if title:
        # 标题只放在说明页顶上，不碰数据页 —— 数据页第 1 行必须是表头。
        guide.insert_rows(1)
        guide["A1"] = title
        guide["A1"].font = Font(bold=True, size=13)
        guide.merge_cells("A1:F1")

    buffer = BytesIO()
    book.save(buffer)
    return buffer.getvalue()


def template_filename(profile_name: str) -> str:
    """给下载的文件一个能看懂又不带本机路径的名字。"""
    safe = re.sub(r"[^0-9A-Za-z_.\-\u4e00-\u9fff]+", "_", profile_name).strip("_")
    return f"{safe or 'profile'}_填报模板.xlsx"
