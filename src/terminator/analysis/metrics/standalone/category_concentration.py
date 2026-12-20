from __future__ import annotations

from typing import Any

from terminator.config.schema import MetricDefinition


def _pct(part: int, whole: int) -> float:
    return round(part / whole * 100, 2) if whole else 0.0


def _ratio(part: int, whole: int) -> float:
    return part / whole if whole else 0.0


def _sorted_provinces(pairs: list[tuple[str, int]]) -> list[tuple[str, int]]:
    return sorted(pairs, key=lambda item: (-item[1], item[0]))


from collections import Counter, defaultdict
from math import isfinite

from terminator.analysis.metrics.standalone.contributions import docs
from terminator.analysis.metrics.standalone.group_ranking import ordering

EXACT_KEYS = ("concentration_category_key", "concentration_region_key", "concentration_count_key")
MAX_EXACT_GROUPS = 100_000


def exact_keys(params, inputs):
    actual = tuple(params.get(k) for k in EXACT_KEYS)
    if set(inputs) != {"source"} or any(not isinstance(x, str) or not x.strip() for x in actual) or len(set(actual)) != 3:
        raise ValueError("精确集中度须绑定一个上游结果及两个不同的业务键、一个计数列")
    size = params.get("cr_size", 3)
    if type(size) is not int or not 1 <= size <= 50:
        raise ValueError("集中度头部组数须为 1–50")
    if params.get("scope","default") != "default" or set(params) & {"query","filter","level1_field","province_field","lq_threshold","hhi_labels",
                                           "level1_size","province_size","hhi_levels","detail_limit"}:
        raise ValueError("复用完整聚合与旧数据字段、取数范围、显示上限或旧阈值不能混用")
    return actual


def check_exact_binding(definition, definitions):
    inputs = definition.get("inputs") or {}
    if not inputs and not set(EXACT_KEYS) & definition.keys():
        return
    category, region, count = exact_keys(definition, inputs)
    source = definitions.get(inputs["source"])
    if (not source or source.get("module") != "aggregate" or inputs["source"] == definition.get("id")
            or {m.get("key") for m in source.get("dimensions", []) if isinstance(m, dict)} != {category, region}
            or len(source.get("dimensions", [])) != 2
            or sum(isinstance(m, dict) and m.get("key") == count and m.get("op") == "count"
                   for m in source.get("measures", [])) != 1):
        raise ValueError("精确集中度只使用同方案公开的完整类别×地区聚合计数，不能裁掉原粒度")


def exact_result(params, result, inputs):
    from terminator.analysis.metrics.result_contract import composition_coverage

    category_key, region_key, count_key = exact_keys(params, inputs)
    top_n = params.get("cr_size", 3)
    source = result.get("items")

    def reject(note, unallocated=None):
        return {"rows": [], "detail_rows": [], "complete": False, "status":"incomplete", "reason":note,
                "unallocated":unallocated, "rowset_coverage":{"rows":"unavailable","detail_rows":"unavailable"}}

    if (composition_coverage(result, "items") != "complete" or result.get("approximate") is not False
            or not isinstance(source, list) or len(source)>MAX_EXACT_GROUPS
            or type(result.get("group_count")) is int and result["group_count"] != len(source)):
        return reject("上游未证明是完整地区类别行域，不计算CR、HHI或LQ")
    pairs = defaultdict(Counter)
    region_totals = Counter()
    display_names = {}
    unallocated = 0
    for fact in source:
        if not isinstance(fact, dict) or not all(k in fact for k in (category_key, region_key, count_key)):
            return reject("公开聚合的完整键或计数列缺失")
        c, r, n = fact[category_key], fact[region_key], fact[count_key]
        if type(n) is not int or n < 0:
            return reject("计数须为非负整数，不把空值、浮点或坏类型当0")
        if any(type(k) not in (str, bool, int, float, type(None)) or type(k) is float and not isfinite(k)
               for k in (c, r)):
            return reject("上游业务键不再是公开标量")
        if c is None or r is None or c == "" or r == "":
            unallocated += n
            continue
        category, region = ordering(c), ordering(r)
        if region in pairs[category]:
            return reject("类别和地区业务键重复，未自动加总重复结果")
        display_names[category], display_names[region] = c, r
        pairs[category][region] = n
        region_totals[region] += n
    if unallocated:
        return reject("有事实缺少授权类别或地区键，不能按部分数据给全量集中度", unallocated)
    total = sum(region_totals.values())
    rows, details = [], []
    for category, counts in sorted(pairs.items()):
        base = sum(counts.values())
        full_rank = sorted(counts, key=lambda r: (-counts[r], r))
        ranked = [r for r in full_rank if counts[r]]
        lead = ranked[0] if ranked else None
        lq = {}
        for region in full_rank:
            count = counts[region]
            national_share = count/base if base else None
            within_region = count/region_totals[region] if region_totals[region] else None
            lq[region] = national_share / (region_totals[region]/total) if national_share is not None and region_totals[region] and total else None
            details.append({"level1":display_names[category],"province":display_names[region],"count":count,
                            "share_in_level1_pct":100*national_share if national_share is not None else None,
                            "share_in_province_pct":100*within_region if within_region is not None else None,
                            "lq":lq[region]})
        best = min((r for r in ranked if lq[r] is not None), key=lambda r: (-lq[r],r), default=None)
        head = ranked[:top_n]
        rows.append({"level1":display_names[category], "count":base,
                     "top_province":display_names[lead] if lead is not None else None,
                     "top_province_count":counts[lead] if lead is not None else None,
                     "top_share_pct":counts[lead]*100/base if lead is not None else None,
                     "top_province_lq":lq[lead] if lead is not None else None,
                     "cr3_provinces":"；".join(str(display_names[r]) for r in head),
                     "cr3_share_pct":sum(counts[r] for r in head)*100/base if base else None,
                     "hhi":sum((counts[r]/base)**2 for r in ranked) if base else None,
                     "lq_province":display_names[best] if best is not None else None,
                     "lq_value":lq[best] if best is not None else None})
    return {"rows": rows, "detail_rows": details, "total": total, "unallocated":0, "complete":True,
            "approximate":False,"status":"ok" if total else "empty",
            "rowset_coverage":{"rows":"complete","detail_rows":"complete"}}


class Module:
    module = "category_concentration"
    EXACT_FORM = {
        "concentration_category_key": docs("string", "公开的类别键", formOmit="选择完整地域聚合的类别键"),
        "concentration_region_key": docs("string", "公开的地区键", formOmit="选择完整地域聚合的地区键"),
        "concentration_count_key": docs("string", "公开的计数度量", formOmit="选择完整地域聚合的计数列"),
    }
    PARAM_SCHEMA = {**EXACT_FORM, "cr_size": docs("integer", "头部规模，默认三组，1–50")}
    PARAM_KEYS = tuple(EXACT_FORM) + (
        "cr_size",
        "detail_limit",
        "hhi_labels",
        "hhi_levels",
        "level1_field",
        "level1_size",
        "lq_threshold",
        "province_field",
        "province_separator",
        "province_size",
    )

    def build_query(self, definition: MetricDefinition, context: dict[str, Any]) -> dict[str, Any]:
        if definition.inputs or set(EXACT_KEYS) & definition.params.keys():
            exact_keys(definition.params, definition.inputs)
            return None
        level1_field = definition.text_param("level1_field", default="category")
        province_field = definition.text_param("province_field", default="region")
        level1_size = definition.int_param("level1_size", default=10)
        province_size = definition.int_param("province_size", default=40)
        return {
            "size": 0,
            "track_total_hits": True,
            "query": dict(context.get("query") or {"match_all": {}}),
            "aggs": {
                definition.id: {
                    "terms": {"field": level1_field, "size": level1_size},
                    "aggs": {
                        definition.id + "_inner": {
                            "terms": {"field": province_field, "size": province_size}
                        }
                    },
                },
                definition.id + "_all": {
                    "terms": {"field": province_field, "size": province_size}
                },
            },
        }

    def normalize(self, definition: MetricDefinition, response: dict[str, Any], context: dict[str, Any]) -> dict[str, Any]:
        if definition.inputs or set(EXACT_KEYS) & definition.params.keys():
            return exact_result(definition.params, (context.get("metric_inputs") or {}).get("source") or {}, definition.inputs)
        inner_name = definition.id + "_inner"
        all_name = definition.id + "_all"
        separator = definition.text_param("province_separator", default="；")
        cr_size = definition.int_param("cr_size", default=3)
        detail_limit = definition.int_param("detail_limit", default=2000)
        levels = definition.map_param("hhi_levels")
        labels = definition.map_param("hhi_labels")
        low = levels.get("low")
        mid = levels.get("mid")
        lq_threshold = definition.params.get("lq_threshold")

        total = int(response.get("hits", {}).get("total", {}).get("value", 0) or 0)
        aggregations = response.get("aggregations", {}) or {}
        province_total = {
            str(bucket.get("key")): int(bucket.get("doc_count") or 0)
            for bucket in aggregations.get(all_name, {}).get("buckets", [])
        }

        def judge(hhi: float) -> str:
            if low is not None and hhi < float(low):
                return str(labels.get("low") or "")
            if mid is not None and hhi > float(mid):
                return str(labels.get("high") or "")
            return str(labels.get("mid") or "")

        def concentration(pairs: list[tuple[str, int]], base: int) -> dict[str, Any]:
            ordered = _sorted_provinces(pairs)
            if not ordered or not base:
                return {
                    "top_province": "",
                    "top_province_count": 0,
                    "top_share_pct": 0.0,
                    "cr3_provinces": "",
                    "cr3_share_pct": 0.0,
                    "hhi": 0.0,
                    "hhi_level": "",
                    "province_count": len(ordered),
                }
            head = ordered[:cr_size]
            hhi = round(sum(_ratio(count, base) ** 2 for _, count in ordered), 4)
            return {
                "top_province": ordered[0][0],
                "top_province_count": ordered[0][1],
                "top_share_pct": _pct(ordered[0][1], base),
                "cr3_provinces": separator.join(name for name, _ in head),
                "cr3_share_pct": _pct(sum(count for _, count in head), base),
                "hhi": hhi,
                "hhi_level": judge(hhi),
                "province_count": len(ordered),
            }

        rows: list[dict[str, Any]] = []
        detail_rows: list[dict[str, Any]] = []
        for bucket in aggregations.get(definition.id, {}).get("buckets", []):
            level1 = str(bucket.get("key"))
            level_total = int(bucket.get("doc_count") or 0)
            pairs = [
                (str(sub.get("key")), int(sub.get("doc_count") or 0))
                for sub in bucket.get(inner_name, {}).get("buckets", [])
            ]
            ordered = _sorted_provinces(pairs)
            row: dict[str, Any] = {
                "level1": level1,
                "count": level_total,
                "share_pct": _pct(level_total, total),
            }
            row.update(concentration(ordered, level_total))
            lq_pairs: list[tuple[str, float]] = []
            for province, count in ordered:
                share_in_level1 = _ratio(count, level_total)
                share_in_all = _ratio(province_total.get(province, 0), total)
                lq = round(share_in_level1 / share_in_all, 2) if share_in_all else 0.0
                lq_pairs.append((province, lq))
                detail_rows.append({
                    "level1": level1,
                    "province": province,
                    "count": count,
                    "share_pct": _pct(count, level_total),
                    "share_in_level1_pct": _pct(count, level_total),
                    "share_in_province_pct": _pct(count, province_total.get(province, 0)),
                    "lq": lq,
                })
            if lq_pairs:
                best_province, best_lq = max(lq_pairs, key=lambda item: (item[1], item[0]))
                row["lq_province"] = best_province
                row["lq_value"] = best_lq
            else:
                row["lq_province"] = ""
                row["lq_value"] = 0.0
            if lq_threshold is not None:
                above = [name for name, value in sorted(lq_pairs, key=lambda item: (-item[1], item[0]))
                         if value > float(lq_threshold)]
                row["lq_above_provinces"] = separator.join(above)
                row["lq_above_count"] = len(above)
            rows.append(row)

        rows.sort(key=lambda item: (-item["count"], item["level1"]))
        detail_rows.sort(key=lambda item: (-item["count"], item["level1"], item["province"]))
        summary = concentration(list(province_total.items()), total)
        summary["count"] = total
        return {
            "id": definition.id,
            "rows": rows,
            "detail_rows": detail_rows[:detail_limit] if detail_limit > 0 else detail_rows,
            "detail_total": len(detail_rows),
            "summary": summary,
            "total": total,
        }
