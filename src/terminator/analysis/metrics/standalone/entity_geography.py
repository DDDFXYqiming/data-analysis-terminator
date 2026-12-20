"""Geographic source facts on the existing exact portable aggregators."""
from collections import Counter, defaultdict
from dataclasses import dataclass

from terminator.analysis.metrics.standalone.contributions import decimal, docs
from terminator.analysis.metrics.standalone.duplicate_exact import calendar_month
from terminator.analysis.portable import AnalysisSpec, Dimension, Measure
from terminator.analysis.portable.definition import DATES, NUMERIC, TEXT

VIEWS = ("detail", "grids")
DETAIL = ("month", "region", "city", "county", "category", "label")
GRID_COUNTS = ("observed_rows", "usable_grid_rows", "missing_grid_rows", "active_grids", "total_grids")
DETAIL_COUNTS = ("observed_rows", "region_rows", "month_rows")
STATUS = {
    "ok": "可算", "missing_key": "缺地区或账期", "missing_grid": "本组网格码全空",
    "missing_total": "未选权威全量网格数或本组未报齐", "conflict": "全量网格数不一致或无效",
    "zero_total": "权威全量网格数为零", "exceeds_total": "活跃网格多于权威全量",
}


def mode(params):
    return params.get("geo_view", "detail")


@dataclass(frozen=True)
class Rules:
    view: str
    fields: dict
    month_grain: str | None
    prefix: int | None
    total: str | None

    @classmethod
    def parse(cls, params, types):
        view = mode(params)
        if view not in VIEWS:
            raise ValueError("地理核对请选择完整路径或地区月网格视图")
        fields = {"month": params.get("geo_month_field"), "region": params.get("geo_region_field")}
        extra = DETAIL[2:] if view == "detail" else ["grid"]
        fields.update((name, params.get(f"geo_{name}_field")) for name in extra)
        if (any(not isinstance(value, str) or not value or value != value.strip() for value in fields.values())
                or len(set(fields.values())) != len(fields)):
            raise ValueError("请显式选择独立的账期、地区及该视图需要的字段")
        month_type = types.get(fields["month"])
        if month_type not in TEXT | DATES or any(types.get(field) not in TEXT for key, field in fields.items() if key != "month"):
            raise ValueError("请使用方案声明的文本地理/分类编码和有效账期字段")
        prefix = params.get("geo_city_prefix_length")
        if prefix is not None and (view != "detail" or type(prefix) is not int or not 1 <= prefix <= 32):
            raise ValueError("仅完整路径可选择地市编码前缀，长度须为 1 至 32")
        total = params.get("geo_grid_total_field")
        if total is not None and (view != "grids" or not isinstance(total, str) or total in fields.values()
                                  or types.get(total) not in NUMERIC):
            raise ValueError("仅地区月网格可选择独立的权威全量网格数值字段")
        return cls(view, fields, "month" if month_type in DATES else None, prefix, total)

    def analysis(self):
        dimensions = [Dimension(key=key, field=source, grain=self.month_grain if key == "month" else None)
                      for key, source in self.fields.items()]
        measures = [Measure(key="n", op="count")]
        if self.total:
            measures.extend(Measure(key=key, op=op, field=self.total) for key, op in
                            (("total_present", "present"), ("total_min", "min"), ("total_max", "max")))
        return AnalysisSpec(dimensions=dimensions, measures=measures)


def _text(value):
    return value if isinstance(value, str) and value.strip() else None


def _order(keys):
    return tuple((v is None, v or "") for v in keys)


def _period(raw):
    return calendar_month(raw) or None


def _pct(n, d):
    return round(100 * n / d, 6) if n is not None and d else None


def detail_rows(rules, items):
    paths, regions, periods = Counter(), Counter(), Counter()
    for item in items:
        month, region = _period(item["month"]), _text(item["region"])
        city = _text(item["city"])
        if city is not None and rules.prefix is not None:
            city = city[:rules.prefix] if len(city) >= rules.prefix else None
        row = (month, region, city, *(_text(item[k]) for k in DETAIL[3:]))
        n = item["n"]
        paths[row] += n
        if month:
            periods[month] += n
            if region:
                regions[month, region] += n
    result = []
    for row, n in sorted(paths.items(), key=lambda entry: _order(entry[0])):
        month, region, *_ = row
        reg = regions[month, region] if month and region else None
        denom = periods[month] if month else None
        result.append({**dict(zip(DETAIL,row,strict=True)), "observed_rows": n, "region_rows": reg,
                       "month_rows": denom, "region_pct": _pct(reg,denom), "path_pct": _pct(n,denom)})
    return result


def grid_rows(rules, items):
    by_region = defaultdict(list)
    for item in items:
        by_region[_period(item["month"]), _text(item["region"])].append(item)
    results = []
    for (month, region), grp in sorted(by_region.items(), key=lambda entry: _order(entry[0])):
        observed = sum(item["n"] for item in grp)
        known = [item for item in grp if _text(item["grid"]) is not None]
        usable = sum(item["n"] for item in known)
        active = len({_text(item["grid"]) for item in known}) if month and region else None
        total, coverage = None, None
        if active is None:
            state = "missing_key"
        elif rules.total is None or sum(item["total_present"] for item in grp) != observed:
            state = "missing_grid" if not usable else "missing_total"
        else:
            bounds = {decimal(item[k]) for item in grp for k in ("total_min","total_max")}
            value = next(iter(bounds)) if len(bounds) == 1 else None
            if value is None or value < 0 or value != value.to_integral_value():
                state = "conflict"
            else:
                total = int(value)
                state = "missing_grid" if not usable else "exceeds_total" if active > total and total else "zero_total" if not total else "ok"
                if state == "ok":
                    coverage = _pct(active,total)
        results.append({"month":month,"region":region,"observed_rows":observed,"usable_grid_rows":usable,
                        "missing_grid_rows":observed-usable,"active_grids":active,"total_grids":total,
                        "grid_coverage_pct":coverage,"state":state,"state_label":STATUS[state]})
    return results


class Module:
    module = "entity_geography"
    DESCRIPTION = "在完整授权范围核对地理路径、地区月占比与活跃网格"
    ANALYSIS_NEEDS_CONTEXT = True
    EXACT_RESULT_VALUES = True
    PARAM_SCHEMA = {
        "geo_view": docs("enum", "地理视图：detail 完整路径 / grids 地区月活跃网格", options=list(VIEWS), default="detail"),
        "geo_month_field": docs("string", "统计账期字段", True, fieldType="any"),
        "geo_region_field": docs("string", "地区（省级父路径）", True, fieldType="not_datetime"),
        "geo_city_field": docs("string", "完整路径：地市原始编码", fieldType="not_datetime"),
        "geo_city_prefix_length": docs("integer", "完整路径：截取地市前几字符，过短编码留空"),
        "geo_county_field": docs("string", "完整路径：县区编码", fieldType="not_datetime"),
        "geo_category_field": docs("string", "完整路径：主分类字段", fieldType="not_datetime"),
        "geo_label_field": docs("string", "完整路径：主标签字段", fieldType="not_datetime"),
        "geo_grid_field": docs("string", "地区月网格：原始网格编码", fieldType="not_datetime"),
        "geo_grid_total_field": docs("string", "可选：本地区同月权威全量网格数，需全组所填一致", fieldType="numeric"),
    }
    PARAM_KEYS = tuple(PARAM_SCHEMA)

    def build_analysis(self, definition, context):
        if definition.inputs or definition.params.get("scope", "default") != "default":
            raise ValueError("地理核对只使用当前方案的授权范围")
        return Rules.parse(definition.params, context["data_profile"].get("field_types") or {}).analysis()

    def build_query(self, definition, context):
        return None

    def normalize(self, definition, response, context):
        rows = response.get("items")
        if (response.get("complete") is not True or response.get("approximate") is not False
                or response.get("engine") not in ("duckdb", "elasticsearch") or not isinstance(rows, list)
                or type(response.get("total")) is not int or response.get("groups") != len(rows)
                or any(not isinstance(item, dict) or type(item.get("n")) is not int or item["n"] < 1 for item in rows)
                or sum(item["n"] for item in rows) != response["total"]):
            raise ValueError("未证实地理全量分组，不计算部分计数或比例")
        rules = Rules.parse(definition.params, context["data_profile"].get("field_types") or {})
        key = "geo_detail_rows" if rules.view == "detail" else "geo_grid_rows"
        values = detail_rows(rules, rows) if rules.view == "detail" else grid_rows(rules, rows)
        if sum(item["observed_rows"] for item in values) != response["total"]:
            raise ValueError("地理结果与完整命中行数不一致")
        return {"id": definition.id, key: values, "total": response["total"], "source_engine": response["engine"],
                "source_version": response.get("version"), "rowset_coverage": {key: "complete"},
                **({"units": {**dict.fromkeys(GRID_COUNTS[:3], "条"), "active_grids": "个",
                              "total_grids": "个", "grid_coverage_pct": "%"}} if rules.view == "grids" else {})}
