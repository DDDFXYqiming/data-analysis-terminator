"""Attach known in-scope province rankings without changing the source rowset."""
from hashlib import sha256
import json

from terminator.render.table_rows import table_cell

COLUMN = "_dat_province_names"


def metric_ids(section):
    for block in section.get("blocks") or []:
        if not isinstance(block, dict):
            continue
        if block.get("type") == "row":
            yield from metric_ids(block)
        config = block.get("province_column")
        if block.get("type") == "table" and isinstance(config, dict) and isinstance(config.get("metric"), str):
            yield config["metric"]


def scope_proof(definition, body, context, index):
    module = definition.module
    field = definition.text_param("group_field" if module == "trend_stats" else "field",
                                  default="subcategory" if module == "subcategory_regions" else "")
    parent = definition.text_param("parent_field") if module == "subcategory_regions" else ""
    query = body.get("query") or {"match_all": {}}
    digest = sha256(json.dumps([index, query], sort_keys=True, ensure_ascii=False).encode()).hexdigest()
    month = context.get("target_month") if definition.params.get("scope") != "all" else None
    return dict(signature=digest, field=field, parent=parent, module=module, month=month)


def with_lookup(data, block, source):
    base, side = data.get("_province_scope"), source.get("_province_scope")
    config = block["province_column"]
    if not base or not side:
        status = "待取数"
    elif (side["module"] != "subcategory_regions" or side["signature"] != base["signature"]
          or not side["field"] or side["field"] != base["field"] or side["parent"] != base["parent"]
          or (side["parent"] and not config.get("parent"))
          or (base["module"] == "trend_stats" and not base.get("month"))):
        status = "范围或分组不一致"
    else:
        status = ""
    entries = [] if status else [{
        "parent": row.get("level1", ""), "child": row["level2"], "count": row["count"],
        "names": [p["province"] for p in row["by_province"]],
        "uncertain": row.get("province_uncertain", False),
    } for row in source.get("rows") or []]
    return {**data, "_province_lookup": {"metric": config["metric"], "status": status, "rows": entries,
                                         "parent": bool(side and side["parent"]),
                                         "capacity": source.get("_province_capacity", 0)}}


def append_column(columns, rows, block, data):
    config = block["province_column"]
    n = 5 if config.get("top") == 5 else 3
    lookup = data.get("_province_lookup") or {}
    matches = {(r["parent"], r["child"]): r for r in lookup.get("rows", ())}
    result = []
    for row in rows:
        parent = table_cell(row, config.get("parent", "")) if lookup.get("parent") else ""
        child = table_cell(row, config.get("child", "")) if config.get("child") else None
        count = row.get("latest" if (data.get("_province_scope") or {}).get("module") == "trend_stats" else "count")
        found = matches.get((str(parent), str(child))) if child is not None and parent is not None else None
        if lookup.get("metric") != config["metric"]:
            value = "待取数"
        elif lookup.get("status"):
            value = lookup["status"]
        elif lookup.get("capacity", 0) < n:
            value = "来源上限不足"
        elif found and count != found["count"]:
            value = "统计数量不一致"
        elif found and found["uncertain"]:
            value = "排名未核实"
        elif found:
            value = "、".join(found["names"][:n]) or "—"
        else:
            value = "—"
        result.append({**row, COLUMN: value})
    return [*columns, {"key": COLUMN, "label": "主要省份"}], result
