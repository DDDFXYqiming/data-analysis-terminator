"""Generate two portable profiles and their synthetic data (no credentials or saved grants)."""
from __future__ import annotations

import argparse
import csv
import json
from pathlib import Path
from zipfile import ZipFile

CATALOG = "exhibition_889"
DEVICES = "equipment_889"
# The package doesn't transfer privileges. After publishing a dictionary in the
# destination profile, replace this deliberately unbound reference with its ID.
UNBOUND = "ev_" + "0" * 32
KEYS = ["period", "hall", "code"]
DICT_FIELDS = ["period", "parent", "child", "definition"]
CLASS_SHEET = "馆别分类核对"
ACTION_SHEET = "治理覆盖与情景"
SUMMARY_SHEET = "当前范围与回执"


def eq(field, value):
    return {"field": field, "op": "eq", "value": value}


def columns(*pairs):
    return [{"key": k, "label": label} for k, label in pairs]


def profile(title, fields, metrics, ledgers, blocks):
    return {
        "data": {"engine": "duckdb", "adapter": "field_pool", "date_field": "day", "month_field": "period",
                 "field_types": fields, "required_fields": list(fields)},
        "metrics": {"metrics": metrics},
        "report": {"title": title, "chapters": [{"id": "main", "title": title, "sections": [{
            "id": "evidence", "title": "事实与状态", "renderer": "table_section",
            "metrics": list(dict.fromkeys(block["metric"] for block in blocks)),
        }]}], "outputs": {"docx": [{"key": "word", "filename": "evidence.docx"}]}},
        "render": {"ledgers": ledgers, "ledger_directory": True,
                   "content_templates": {"sections": {"evidence": {"blocks": blocks}}}},
    }


def sheet(name, rowset, cols, **extra):
    return {"sheet_name": name, "rows": rowset, "columns": cols, "limit_unbounded": True, **extra}


def section(name, metric, rowset, cols):
    return {"type": "table", "title": name, "metric": metric, "rows": rowset, "columns": cols}


def catalog(source=UNBOUND, version=1):
    fields = {"day": "date", **dict.fromkeys([*KEYS, "kind", "tag"], "keyword")}
    full = [eq("kind", "exhibit")]
    filtered = [*full, eq("tag", "featured")]
    metrics = [
        {"id": "counts", "module": "aggregate",
         "dimensions": [{"key": field, "field": field} for field in KEYS],
         "filters": [{"field": "kind", "op": "in", "value": ["exhibit", "explicit_zero"]}],
         "measures": [{"key": "observed", "op": "count", "where": full, "unit": "条"},
                      {"key": "featured", "op": "count", "where": filtered, "unit": "条"}]},
        {"id": "rate", "module": "row_formula", "inputs": {"source": "counts"},
         "formula_result_rows": "items", "formula_result_grain": KEYS,
         "formula_bindings": ["n=featured", "d=observed"], "formula_expression": "n / d"},
        {"id": "paired", "module": "result_key_join", "inputs": {"left": "counts", "right": "rate"},
         "join_keys": KEYS, "join_left_rows": "items", "join_right_rows": "rows",
         "join_left_keys": KEYS, "join_right_keys": KEYS,
         "join_left_columns": ["observed=observed", "featured=featured"],
         "join_right_columns": ["formula_value=rate"], "join_mode": "left"},
        {"id": "catalog", "module": "auxiliary_evidence", "inputs": {"facts": "paired"},
         "evidence_mode": "classification", "evidence_source": source, "evidence_version": version,
         "evidence_fact_rows": "rows", "evidence_fact_period": "period", "evidence_fact_parent": "hall",
         "evidence_fact_child": "code", "evidence_fact_denominator": "observed",
         "evidence_fact_numerator": "featured", "evidence_fact_value": "rate"},
        {"id": "independent", "module": "aggregate", "filters": full,
         "measures": [{"key": "verified", "op": "count", "unit": "条"}]},
    ]
    display = columns(("period", "账期"), ("parent", "馆别"), ("child", "编码"), ("definition", "字典说明"),
                      ("fact_denominator", "全量数"), ("fact_numerator", "条件数"), ("fact_value", "比率"),
                      ("evidence_state", "资料状态"), ("source_version", "资料版本"))
    display[4]["number_display"] = {"kind": "number", "digits": 0, "group": True}
    display[5]["number_display"] = {"kind": "number", "digits": 0, "group": True}
    display[6]["number_display"] = {"kind": "ratio", "digits": 0}
    check = {"label": "分类事实与独立事项计数", "actual": {"kind": "sum", "column": "observed"},
             "control": {"kind": "metric", "metric": "independent", "field": "values.verified"}}
    result = profile("合成展览字典与事实", fields, metrics,
                     {"classes": {"metric": "catalog", "sheets": [sheet(CLASS_SHEET, "rows", display)]},
                      "verified": {"metric": "paired", "sheets": [
                          sheet("已报计数核对", "rows", columns(("period", "账期"), ("hall", "馆别"),
                                ("code", "编码"), ("observed", "已报数量")), reconciliation=[check])]}},
                     [section(CLASS_SHEET, "catalog", "rows", display)])
    result["data"]["target_month"] = "2026-03"
    return result


def governance(reverse=False):
    priority = (2, 1) if reverse else (1, 2)
    return {
        "id": "actions", "module": "action_plan", "governance_assignment": "first",
        "governance_record_field": "serial", "governance_window_field": "period",
        "governance_repeat_fields": ["station", "device", "note"],
        "governance_actions": [
            {"key": "calibrate", "label": "校准复核", "fraction": .5, "priority": priority[0],
             "condition": {"field": "note", "op": "contains", "value": "校准"}},
            {"key": "review", "label": "待复查", "fraction": .25, "priority": priority[1],
             "condition": eq("tag", "待复查")},
        ],
    }


def equipment():
    fields = {"day": "date", **dict.fromkeys(["period", "serial", "station", "device", "tag", "note"], "keyword")}
    actions = columns(("key", "动作键"), ("label", "动作"), ("covered", "独立候选数"),
                      ("assigned", "优先去重覆盖"), ("whole_extra", "全期留一余量"),
                      ("window_extra", "按月留一余量"), ("scenario_reduction", "情景推算"),
                      ("awaiting_evidence", "待核量"), ("actual_reduction", "已核实减少"))
    summary = columns(("total", "实际范围"), ("union_covered", "动作联合覆盖"), ("overlap_rows", "候选交集"),
                      ("receipt_state", "回执状态"), ("actual_reduction", "已核实减少"))
    return profile("合成设备动作情景", fields, [governance()], {"actions": {"metric": "actions", "sheets": [
        sheet(ACTION_SHEET, "rows", actions), sheet(SUMMARY_SHEET, "summaryRows", summary),
    ]}}, [section(ACTION_SHEET, "actions", "rows", actions), section(SUMMARY_SHEET, "actions", "summaryRows", summary)])


def write_csv(path, fields, rows):
    with path.open("w", encoding="utf-8-sig", newline="") as stream:
        out = csv.writer(stream)
        out.writerow(fields)
        out.writerows(rows)


def write_bundle(path, parts):
    with ZipFile(path, "w") as bundle:
        for part, data in parts.items():
            bundle.writestr(f"{path.stem}/{part}.json", json.dumps(data, ensure_ascii=False, indent=2))


def catalog_records():
    for i in range(1234):
        yield ("2026-03-15", "2026-03", "甲馆", "007", "exhibit", "featured" if i < 617 else "regular")
    yield ("2026-03-15", "2026-03", "乙馆", "007", "exhibit", "regular")
    yield ("2026-03-15", "2026-03", "甲馆", "009", "explicit_zero", "")
    yield ("2026-03-15", "2026-03", "甲馆", "001", "exhibit", "regular")  # old meaning is not current


def dictionary_rows(version):
    suffix = "（新版）" if version == 2 else ""
    return [
        ("2026-03", "乙馆", "007", "乙馆的陶器" + suffix),
        ("2026-03", "甲馆", "007", "甲馆的织品" + suffix),
        ("2026-03", "甲馆", "009", "已接到零事项回执"),
        ("2026-03", "丙馆", "007", "只登记定义，当前期缺报"),
        ("2026-02", "甲馆", "001", "仅二月生效的旧码" if version == 1 else "旧码第二版说明"),
        # v2 advances the validity window of this separate dictionary entry.
        ("2026-03" if version == 1 else "2026-04", "丁馆", "008", "本版本指定生效期"),
    ]


DEVICE_INITIAL = [
    ("2026-03-01", "2026-03", "TEST-A1", "甲站", "设备 07", "待复查", "例行校准"),
    ("2026-03-02", "2026-03", "TEST-A2", "甲站", "设备 07", "待复查", "例行校准"),
    ("2026-04-01", "2026-04", "TEST-A3", "甲站", "设备 07", "待复查", "例行校准"),
    ("2026-03-02", "2026-03", "TEST-A4", "甲站", "设备 07", "待复查", "换件"),
    ("2026-03-03", "2026-03", "TEST-A5", "甲站", "设备 07", "待复查", "换件"),
    ("2026-03-01", "2026-03", "TEST-B1", "乙站", "设备 07", "已复查", "例行校准"),
    ("2026-03-01", "2026-03", "TEST-B2", "乙站", "设备 07", "已复查", "日常检查"),
]
DEVICE_APPEND = [("2026-05-06", "2026-05", "TEST-A6", "甲站", "设备 07", "待复查", "例行校准")]


def generate(output):
    output.mkdir(parents=True, exist_ok=False)
    a, b = catalog(), equipment()
    write_bundle(output / f"{CATALOG}.zip", a)
    write_bundle(output / f"{DEVICES}.zip", b)
    write_csv(output / "exhibits.csv", a["data"]["required_fields"], catalog_records())
    for version in (1, 2):
        write_csv(output / f"dictionary-v{version}.csv", DICT_FIELDS, dictionary_rows(version))
    original = dictionary_rows(1)
    write_csv(output / "dictionary-conflict.csv", DICT_FIELDS, [*original, (*original[0][:-1], "不同定义")])
    write_csv(output / "devices.csv", b["data"]["required_fields"], DEVICE_INITIAL)
    write_csv(output / "devices-append.csv", b["data"]["required_fields"], DEVICE_APPEND)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    generate(parser.parse_args().output)
