from __future__ import annotations

from pathlib import Path
from typing import Any

from pydantic import Field

from terminator.analysis.portable import AnalysisSpec, Condition
from terminator.analysis.portable.definition import DATES, NUMERIC, TEXT, Name, Offset, StrictModel
from terminator.analysis.portable.query import bind
from terminator.data import dataset
from terminator.data.source import local


class AnalysisSetup(StrictModel):
    amount_field: Name | None = None
    amount_label: str = Field(default="合计", min_length=1, max_length=40)
    unit: str = Field(default="", max_length=16)
    distinct_field: Name | None = None
    distinct_label: str = Field(default="去重数", min_length=1, max_length=40)
    time_field: Name | None = None
    group_label: str | None = Field(default=None, min_length=1, max_length=40)
    timezone: Offset = "+08:00"
    filters: list[Condition] = Field(default_factory=list, max_length=32)
    identity_fields: list[Name] = Field(default_factory=list, max_length=8)


def starter(
    name: str, title: str, data: dict, group: str | None, setup: AnalysisSetup, outputs: dict,
) -> dict[str, Any]:
    types = data["field_types"]
    if setup.time_field and types.get(setup.time_field) not in DATES:
        raise ValueError("时间字段请选择日期或日期时间列")
    if group and types.get(group) not in TEXT:
        raise ValueError("排行分组请选择文本或关键词列")
    if setup.amount_field and types.get(setup.amount_field) not in NUMERIC:
        raise ValueError("求和与均值请选择数值列")
    if setup.distinct_field and types.get(setup.distinct_field) not in TEXT | {"integer"}:
        raise ValueError("去重计数请选择文本、关键词或整数列")
    if len(set(setup.identity_fields)) != len(setup.identity_fields) or not set(setup.identity_fields) <= types.keys():
        raise ValueError("行标识只能使用互不重复的字段池列")
    data.update(portable=True, timezone=setup.timezone)
    if setup.identity_fields:
        data["identity_fields"] = setup.identity_fields
    if setup.time_field:
        data["date_field"] = setup.time_field
    measures = [{"key": "records", "op": "count", "unit": "行"}]
    columns = [{"key": "records", "label": "记录数", "format": "int"}]
    if setup.amount_field:
        suffix = f"（{setup.unit}）" if setup.unit else ""
        measures.extend([
            {"key": "valid", "field": setup.amount_field, "op": "count", "unit": "行"},
            {"key": "amount", "field": setup.amount_field, "op": "sum", "unit": setup.unit, "precision": 2},
            {"key": "average", "field": setup.amount_field, "op": "avg", "unit": setup.unit, "precision": 2},
        ])
        columns.extend([
            {"key": "valid", "label": "有效数值行数", "format": "int"},
            {"key": "amount", "label": setup.amount_label + suffix, "format": "float"},
            {"key": "average", "label": "行均值" + suffix, "format": "float"},
        ])
    if setup.distinct_field:
        measures.append({"key": "distinct", "field": setup.distinct_field, "op": "distinct"})
        columns.append({"key": "distinct", "label": setup.distinct_label, "format": "int"})
    metrics, sections, bodies, ledgers = [], [], {}, {}
    value = "amount" if setup.amount_field else "records"

    def add(key: str, label: str, dims: list[dict], labels: list[str], chart: str | None = None):
        cols = [{"key": dim["key"], "label": text} for dim, text in zip(dims, labels, strict=True)] + columns
        order = [{"key": value, "order": "desc"}] if key == "ranking" else []
        labelled = [{**m, "label": c["label"].removesuffix(f"（{m['unit']}）") if m.get("unit") else c["label"]}
                    for m, c in zip(measures, columns, strict=True)]
        params = {"dimensions": [{**d, "label": label} for d, label in zip(dims, labels, strict=True)],
                  "measures": labelled, "sort": order,
                  "filters": [item.model_dump(exclude_none=True) for item in setup.filters]}
        bind(AnalysisSpec.model_validate(params), {"data_profile": data})
        mid = "total_records" if key == "overview" else "by_" + key
        metrics.append({"id": mid, "module": "aggregate", **params})
        sections.append({"id": key, "title": label, "renderer": "table_section", "metrics": [mid]})
        blocks = [{"type": "table", "metric": mid, "rows": "items", "title": label, "columns": cols,
                   "empty_text": "当前筛选范围没有记录。"}]
        if setup.amount_field:
            blocks[0]["note"] = "合计与均值仅统计有数值的行。零计入有效行，空白不计。"
        if chart:
            blocks.append({"type": "chart", "metric": mid, "rows": "items", "chart_type": chart,
                           "label": dims[0]["key"], "value": value,
                           "title": (setup.amount_label if setup.amount_field else "记录数") + " · " + label})
        bodies[key] = {"blocks": blocks}
        ledgers[key] = {"metric": mid, "sheets": [{"sheet_name": label[:31], "rows": "items",
                                                  "columns": [{"key": c["key"], "label": c["label"]} for c in cols],
                                                  "limit": 100000}]}

    add("overview", "数据概览", [], [])
    if setup.time_field:
        month = {"field": setup.time_field, "key": "month", "grain": "month"}
        add("monthly", "月度趋势", [month], ["月份"], "line")
    if group:
        dimension = {"field": group, "key": "group"}
        group_label = setup.group_label or group
        add("ranking", "分组排行", [dimension], [group_label], "bar")
        if setup.time_field:
            add("detail", "分月明细", [month, dimension], ["月份", group_label])
    outputs["docx"] = [{"key": "word", "filename": name + ".docx"}]
    return {
        "data": data, "metrics": {"metrics": metrics},
        "report": {"title": title, "outputs": outputs,
                   "chapters": [{"id": "analysis", "number": 1, "title": "汇总分析", "sections": sections}]},
        "render": {"theme": {"name": name, "primary_color": "#3B32F9"},
                   "content_templates": {"report_title": title, "sections": bodies},
                   "ledger_filename": "分析台账.xlsx", "ledgers": ledgers},
    }


def source_info(path: Path, data: dict) -> dict:
    if not local(data):
        return {}
    recent = dataset.versions(path, data, 5)
    return {
        "datasetId": data["dataset_id"],
        "version": recent[0].version if recent else 0,
        "rowCount": recent[0].rows if recent else 0,
        "createdAt": recent[0].created if recent else None,
        "writable": not recent or recent[0].owner == path.name,
        "versions": [entry.info() for entry in recent],
    }


def validate_binding(body: dict, previous: dict) -> None:
    parts = body["parts"] if isinstance(body.get("parts"), dict) else body
    if "data" not in parts or parts["data"] is None:
        return
    updated = parts["data"]
    if not isinstance(updated, dict):
        raise ValueError("data 必须是对象")
    fixed = ("engine", "dataset_id", "portable", "row_filters", "connected_read_only")
    if local(previous) or previous.get("portable") or previous.get("row_filters"):
        fixed += ("es_index", "identity_fields", "timezone")
    if any(previous.get(key) != updated.get(key) for key in fixed):
        raise ValueError("直接写配置不能切换计算引擎、数据集或授权范围，请另建方案")
