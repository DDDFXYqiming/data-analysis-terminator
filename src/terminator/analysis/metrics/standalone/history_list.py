"""Same-area historical evidence for an explicitly mapped, bounded worklist."""
from __future__ import annotations

import json
import re
from typing import Any

MAX_ROWS = 200
MAX_PAYLOAD = 125_000
FIELDS = {"phrase": 160, "province": 120, "theme": 160, "object": 160, "category": 120,
          "resolved": 80, "year": 30, "problem": 400}


def province_names(text: str) -> list[str]:
    return list(dict.fromkeys(part.strip() for part in re.split(r"[、，,；;]", text) if part.strip()))


def parse_source(value: Any) -> dict | None:
    """Validate saved YAML and the ordinary scalar editor transport equally."""
    if isinstance(value, str):
        try:
            value = json.loads(value) if len(value) <= MAX_PAYLOAD else False
        except (ValueError, RecursionError):
            value = False
    if value is None:
        return None
    if (not isinstance(value, dict) or set(value) != {"rows"} or
            not isinstance(value["rows"], list) or len(value["rows"]) > MAX_ROWS):
        raise ValueError(f"历史清单格式无效或超过 {MAX_ROWS} 行")
    result = []
    for index, item in enumerate(value["rows"], 2):
        if not isinstance(item, dict) or item.keys() - FIELDS.keys():
            raise ValueError(f"历史清单第 {index} 行列映射无效")
        row = {}
        for key, bound in FIELDS.items():
            text = item.get(key, "")
            if not isinstance(text, str) or len(text) > bound or any(
                    ord(char) < 32 and char not in "\t\n\r" for char in text):
                raise ValueError(f"历史清单第 {index} 行有超长或无效文本")
            text = text.strip()
            # These labels can be displayed in the normal XLSX exporter. Do not
            # accept a value the spreadsheet library would turn into a formula.
            if text.startswith("="):
                raise ValueError(f"历史清单第 {index} 行含公式形态的字段，请改为业务文字")
            if text:
                row[key] = text
        provinces = province_names(row.get("province", ""))
        if not row.get("phrase") or not provinces or len(provinces) > 8:
            raise ValueError(f"历史清单第 {index} 行须填匹配短语及 1–8 个同口径省区")
        result.append(row)
    saved = {"rows": result}
    if len(json.dumps(saved, ensure_ascii=False)) > MAX_PAYLOAD:
        raise ValueError("所选历史字段过多，请减少不必要的列、行")
    return saved


def matches(definition):
    source = parse_source(definition.params["history_items"])
    return source["rows"] if source is not None else None


def validate_fields(params: dict, rows: list[dict] | None) -> None:
    if not rows:
        return
    for key, needed, label in (
        ("content_field", True, "明细正文字段"), ("province_field", True, "明细省区字段"),
        ("theme_field", any(row.get("theme") for row in rows), "明细主题字段"),
        ("object_field", any(row.get("object") for row in rows), "明细对象字段"),
    ):
        if needed and (not isinstance(params.get(key), str) or not params[key].strip()):
            raise ValueError("已接入历史清单，请选择" + label)


def _union(clauses):
    return {"bool": {"should": clauses, "minimum_should_match": 1}}


def _in_province(row, province_field):
    return {"terms": {province_field: province_names(row["province"])}}


def _channels(definition, row):
    body = definition.text_param("content_field", default="content")
    theme = definition.text_param("theme_field", default="topic")
    obj = definition.text_param("object_field").strip()
    return {"text": {"match_phrase": {body: row["phrase"]}},
            **({"theme": {"term": {theme: row["theme"]}}} if row.get("theme") else {}),
            **({"object": {"term": {obj: row["object"]}}} if obj and row.get("object") else {})}


def query(definition, context):
    rows = matches(definition)
    if not rows:
        return None
    validate_fields(definition.params, rows)
    province_field = definition.text_param("province_field")
    filters, unions = {}, []
    for i, row in enumerate(rows):
        place, channels = _in_province(row, province_field), _channels(definition, row)
        union = {"bool": {"filter": [place, _union(list(channels.values()))]}}
        unions.append(union)
        filters[f"h{i}"] = union
        for channel, clause in channels.items():
            filters[f"h{i}_{channel}"] = {"bool": {"filter": [place, clause]}}
    return {
        "size": 0,
        "track_total_hits": True,
        "query": {"bool": {"filter": [context.get("query") or {"match_all": {}}, _union(unions)]}},
        "aggs": {"history_scope": {"filters": {"filters": filters}}},
    }


def unavailable(definition, state: str, message: str) -> dict:
    return {"id": definition.id, "rows": [], "all_rows": [], "top_rows": [], "phrase_rows": [],
            "total_items": 0 if state == "empty" else None, "active_items": None, "absent_items": None,
            "unresolved_active": None, "resolved_active": None, "text_active_items": None,
            "theme_active_items": None, "object_active_items": None, "top_provinces": "",
            "total_matches": None, "matched_volume": None, "available": False, "source_path": "",
            "source_state": state, "data_gap": message}


def result(definition, response: dict) -> dict:
    rows = matches(definition)
    if rows is None:
        return unavailable(definition, "unconnected", "历史清单未接入，不能判断本期是否重现")
    if not rows:
        return unavailable(definition, "empty", "已接入空历史清单，没有历史事项可核对")
    buckets = (response.get("aggregations") or {}).get("history_scope", {}).get("buckets", {})
    hits = (response.get("hits") or {}).get("total")
    if hits is None or any(f"h{i}" not in buckets for i in range(len(rows))):
        raise ValueError("未取得完整的历史核对结果，不能把查询缺失或失败记为零")

    def count(key):
        return int(buckets[key]["doc_count"])

    items = []
    grouped = {}
    names = {"text": "正文命中", "theme": "主题命中", "object": "业务对象命中"}
    for i, row in enumerate(rows):
        channels = _channels(definition, row)
        evidence = {key: count(f"h{i}_{key}") if key in channels else None for key in names}
        related = count(f"h{i}")
        item = {
            "year": row.get("year", ""), "category": row.get("category", ""),
            "problem": row.get("problem", ""), "phrase": row["phrase"], "province": row["province"],
            "history_resolved": row.get("resolved", ""), "count": related, "province_count": related,
            "phrase_count": evidence["text"], "theme_count": evidence["theme"], "object_count": evidence["object"],
            "current_status": "本期命中（仍需复核）" if related else "本期未命中（不代表已解决）",
            "match_type": "、".join(names[key] for key in names if evidence[key]),
            "review": "核对同省命中记录，确认是否为同一问题" if related else "核对本期范围与短语覆盖，不据零命中判断解决",
        }
        items.append(item)
        key = (tuple(sorted(province_names(row["province"]))), row["phrase"], row.get("theme"), row.get("object"))
        group = grouped.setdefault(key, {k: item[k] for k in
                                    ("phrase", "province", "count", "phrase_count", "theme_count", "object_count")})
        group["items"] = group.get("items", 0) + 1
        years = group.setdefault("years", [])
        if item["year"] and item["year"] not in years:
            years.append(item["year"])
    items.sort(key=lambda item: -item["count"])
    active = [item for item in items if item["count"]]
    # Mapped labels are shown as provided; a status like “已处理” does not
    # establish whether the old issue was solved or not.
    resolved = {"是", "已解决"}
    unresolved = {"否", "未解决"}
    known = all(item["history_resolved"] in resolved | unresolved for item in active)
    return {
        "id": definition.id, "rows": active[:definition.int_param("limit", default=200)],
        "all_rows": items, "top_rows": active[:definition.int_param("top_count", default=10)],
        "phrase_rows": sorted(grouped.values(), key=lambda item: -item["count"]),
        "total_items": len(items), "active_items": len(active), "absent_items": len(items) - len(active),
        "unresolved_active": sum(item["history_resolved"] in unresolved for item in active) if known else None,
        "resolved_active": sum(item["history_resolved"] in resolved for item in active) if known else None,
        "text_active_items": sum(bool(item["phrase_count"]) for item in items),
        "theme_active_items": sum(bool(item["theme_count"]) for item in items),
        "object_active_items": sum(bool(item["object_count"]) for item in items),
        "top_provinces": "、".join(dict.fromkeys(item["province"] for item in active[:8])),
        "total_matches": int(hits["value"] if isinstance(hits, dict) else hits),
        "matched_volume": sum(item["count"] for item in active),
        "available": True, "source_state": "connected", "source_path": "",
        "data_gap": "" if active else "历史清单已接入，本期同省零命中；不能据此判定已解决",
    }
