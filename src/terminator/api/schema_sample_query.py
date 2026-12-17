"""Evaluate the bounded legacy query shapes used by local preview examples.

Only the synthetic rows passed to this adapter exist. Unsupported expressions
fail closed rather than display a result from a different filter or statistic.
This is not used by production Elasticsearch or local-file execution.
"""
from __future__ import annotations

from collections import defaultdict
from datetime import date, datetime, timedelta, timezone
from fnmatch import fnmatchcase
from itertools import product
from statistics import mean

from terminator.analysis.portable.definition import offset_minutes


class UnsupportedSample(ValueError):
    pass


# Each option here has an implementation below. Do not silently accept a wider
# shape just because a production ES query builder happens to emit it.
_AGG_OPTIONS = {
    "terms": {"field", "size", "order", "min_doc_count", "include", "exclude"},
    "multi_terms": {"terms", "size", "order", "min_doc_count"},
    "date_histogram": {"field", "calendar_interval", "fixed_interval", "time_zone", "format", "min_doc_count"},
    "top_hits": {"_source", "sort", "size"},
    "filters": {"filters"},
    "stats": {"field"}, "avg": {"field"}, "sum": {"field"},
    "min": {"field"}, "max": {"field"}, "value_count": {"field"},
    "cardinality": {"field", "precision_threshold"},
    "range": {"field", "ranges", "keyed"},
    "percentiles": {"field", "percents", "keyed"},
}
_INTERVALS = {
    "hour": "hour", "1h": "hour", "day": "day", "1d": "day",
    "week": "week", "1w": "week", "month": "month", "1M": "month",
    "quarter": "quarter", "1q": "quarter", "year": "year", "1y": "year",
}
_FIXED_INTERVALS = {"1h": "hour", "1d": "day", "24h": "day"}


def _options(value, allowed):
    if not isinstance(value, dict) or set(value) - allowed:
        raise UnsupportedSample("含未实现的样例查询选项")
    return value


def _bounded_int(value, minimum):
    if type(value) is not int or value < minimum:
        raise UnsupportedSample("样例参数必须是有效的整数")
    return value


def _entries(value):
    if not isinstance(value, dict) or len(value) != 1:
        raise UnsupportedSample("只支持单一查询操作")
    return next(iter(value.items()))


def _many(value):
    if isinstance(value, list):
        return value
    return [] if value is None else [value]


def _converted(value, example):
    if isinstance(example, datetime):
        dt = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        return dt if dt.tzinfo is None else dt.astimezone(timezone.utc).replace(tzinfo=None)
    if isinstance(example, date):
        return date.fromisoformat(str(value)[:10])
    if type(example) is bool:
        if value in (True, "true", "1"):
            return True
        if value in (False, "false", "0"):
            return False
        raise UnsupportedSample("未知布尔条件")
    if isinstance(example, (int, float)):
        return float(value)
    return str(value)


def _field(row, key, schema):
    if key not in schema:
        raise UnsupportedSample(f"字段未声明：{key}")
    return row.get(key)


def _match(row, expression, schema):
    op, config = _entries(expression)
    if op in {"match_all", "match_none"}:
        _options(config, set())
        return op == "match_all"
    if op == "bool":
        _options(config, {"must", "filter", "must_not", "should", "minimum_should_match"})
        must, filters = _many(config.get("must")), _many(config.get("filter"))
        denied, should = _many(config.get("must_not")), _many(config.get("should"))
        min_should = _bounded_int(config.get("minimum_should_match", int(bool(should) and not (must or filters))), 0)
        # Do not short circuit: an unknown clause must not silently disappear.
        required = [_match(row, item, schema) for item in must + filters]
        forbidden = [_match(row, item, schema) for item in denied]
        optional = [_match(row, item, schema) for item in should]
        return all(required) and not any(forbidden) and sum(optional) >= min_should
    if op == "exists":
        return bool(_many(_field(row, _options(config, {"field"})["field"], schema)))
    field, wanted = _entries(config)
    values = _many(_field(row, field, schema))
    if op in {"term", "terms"}:
        if op == "term" and isinstance(wanted, dict):
            wanted = _options(wanted, {"value"})["value"]
        wanted_values = wanted if op == "terms" and isinstance(wanted, list) else [wanted]
        if any(type(value) not in {str, bool, int, float} for value in wanted_values):
            raise UnsupportedSample("样例仅支持标量精确匹配")
        return any(v == _converted(w, v) for v in values for w in wanted_values)
    if op == "range":
        bounds = _options(wanted, {"gte", "lte", "gt", "lt", "format"})
        # The synthetic schema has ISO dates and date-times only. Range time
        # zones, date math and arbitrary date formats must not be approximated.
        if bounds.get("format") not in {None, "strict_date_optional_time", "yyyy-MM-dd"}:
            raise UnsupportedSample("未知区间日期格式")
        bounds = {k: v for k, v in bounds.items() if k != "format"}
        compare = {"gte": lambda a, b: a >= b, "lte": lambda a, b: a <= b,
                   "gt": lambda a, b: a > b, "lt": lambda a, b: a < b}
        return any(all(compare[k](v, _converted(w, v)) for k, w in bounds.items()) for v in values)
    if op == "match_phrase":
        if isinstance(wanted, dict) and set(wanted) == {"query"}:
            wanted = wanted["query"]
        if not isinstance(wanted, str):
            raise UnsupportedSample("未知的短语匹配")
        return any(wanted in str(value) for value in values)
    if op == "wildcard":
        if isinstance(wanted, dict):
            _options(wanted, {"value", "case_insensitive"})
            if type(wanted.get("case_insensitive", False)) is not bool:
                raise UnsupportedSample("未知的通配符大小写设置")
        pattern = wanted.get("value") if isinstance(wanted, dict) else wanted
        if not isinstance(pattern, str) or any(c in pattern for c in "[]\\"):
            raise UnsupportedSample("不支持该通配符")
        ignore_case = isinstance(wanted, dict) and wanted.get("case_insensitive")
        return any(fnmatchcase(str(v).lower(), pattern.lower()) if ignore_case else fnmatchcase(str(v), pattern)
                   for v in values)
    raise UnsupportedSample(f"未支持的查询：{op}")


def active_rows(rows, query, schema):
    return [row for row in rows if _match(row, query, schema)]


def _number(value):
    if type(value) is bool or not isinstance(value, (int, float)):
        raise UnsupportedSample("数值统计需要数值字段")
    return value


def _datetime(value):
    if isinstance(value, datetime):
        return value if value.tzinfo is None else value.astimezone(timezone.utc).replace(tzinfo=None)
    if isinstance(value, date):
        return datetime.combine(value, datetime.min.time())
    raise UnsupportedSample("日期聚合需要日期字段")


def _timestamp(value):
    return int(_datetime(value).replace(tzinfo=timezone.utc).timestamp() * 1000)


def _date_bucket(value, interval, offset):
    d = _datetime(value) + offset
    if interval == "hour":
        return d.replace(minute=0, second=0, microsecond=0)
    d = d.replace(hour=0, minute=0, second=0, microsecond=0)
    if interval == "day":
        return d
    if interval == "week":
        return d - timedelta(days=d.weekday())
    if interval == "month":
        return d.replace(day=1)
    if interval == "quarter":
        return d.replace(month=(d.month - 1) // 3 * 3 + 1, day=1)
    return d.replace(month=1, day=1)


def _advance(bucket, interval):
    if interval == "hour":
        return bucket + timedelta(hours=1)
    if interval == "day":
        return bucket + timedelta(days=1)
    if interval == "week":
        return bucket + timedelta(weeks=1)
    months = bucket.year * 12 + bucket.month - 1 + {"month": 1, "quarter": 3, "year": 12}[interval]
    return bucket.replace(year=months // 12, month=months % 12 + 1)


def _formatted(d, fmt, offset=None):
    if fmt in ("yyyy-MM", "%Y-%m", "strict_year_month"):
        return d.strftime("%Y-%m")
    if fmt == "yyyyMM":
        return d.strftime("%Y%m")
    if fmt == "yyyy-MM-dd":
        return d.strftime("%Y-%m-%d")
    if fmt == "yyyy-Q":
        return f"{d.year}-Q{(d.month - 1)//3 + 1}"
    if fmt == "yyyy-MM-dd HH:mm:ss":
        return d.strftime("%Y-%m-%d %H:%M:%S")
    if fmt in (None, "strict_date_optional_time"):
        iso = (d if isinstance(d, datetime) else datetime.combine(d, datetime.min.time())).isoformat(timespec="milliseconds")
        return iso + (offset or "Z")
    raise UnsupportedSample("未支持的日期输出格式")


def _documents(rows, source, sort, limit, schema):
    ordered = list(rows)
    for criterion in reversed(sort):
        if criterion == "_doc":
            continue
        key, specification = _entries(criterion)
        order = specification.get("order") if isinstance(specification, dict) else specification
        if order not in {"asc", "desc"} or (isinstance(specification, dict) and set(specification) != {"order"}):
            raise UnsupportedSample("未知样例排序")
        valid = [r for r in ordered if _field(r, key, schema) is not None]
        empty = [r for r in ordered if _field(r, key, schema) is None]
        ordered = sorted(valid, key=lambda r: r[key], reverse=order == "desc") + empty
    if source is False:
        return []
    if isinstance(source, dict) and set(source) == {"includes"}:
        source = source["includes"]
    if source is not None and not isinstance(source, list):
        raise UnsupportedSample("未知样例投影")
    keys = list(schema) if source is None else source
    return [{"_source": {k: r[k] for k in keys if k in r}} for r in ordered[:max(0, min(24, int(limit)))]]


class SampleSearch:
    def __init__(self, rows, schema, month_field=None, *, allow_builtin_hour=False):
        self.rows, self.schema = rows, schema
        self.month_field = month_field
        self.allow_builtin_hour = allow_builtin_hour
        self.budget = 2048

    def search(self, *, body, index=None):
        _options(body, {"size", "query", "_source", "sort", "aggs", "track_total_hits", "__scroll__", "__standalone__"})
        docs = active_rows(self.rows, body.get("query") or {"match_all": {}}, self.schema)
        # Normalize with the same JSON-safe values an ES response contains.
        hits = _documents(docs, body.get("_source"), body.get("sort") or [], body.get("size", 0), self.schema) if body.get("size") else []
        for hit in hits:
            hit["_source"] = {k: v.isoformat() if isinstance(v, date) else v for k, v in hit["_source"].items()}
        return {"hits": {"total": {"value": len(docs), "relation": "eq"}, "hits": hits},
                "aggregations": self._aggs(body.get("aggs") or {}, docs)}

    def _aggs(self, specifications, docs):
        return {name: self._one(spec, docs) for name, spec in specifications.items()}

    def _one(self, spec, docs):
        self.budget -= 1
        if self.budget < 0:
            raise UnsupportedSample("样例分组过多")
        op, args = _entries({k: v for k, v in spec.items() if k != "aggs"})
        if op != "filter":
            if op not in _AGG_OPTIONS:
                raise UnsupportedSample(f"未支持的聚合：{op}")
            accepted = _AGG_OPTIONS[op]
            if op == "terms" and self.allow_builtin_hour and "sample_hour_field" in args:
                accepted = {"sample_hour_field", "size"}
            _options(args, accepted)
        if "aggs" in spec and op not in {"terms","multi_terms","date_histogram","filter","filters","range"}:
            raise UnsupportedSample("该示例指标不支持子聚合")

        def children(rows):
            return {"doc_count": len(rows), **self._aggs(spec.get("aggs") or {}, rows)}

        if op == "filter":
            return children(active_rows(docs, args, self.schema))
        if op == "filters":
            if set(args) != {"filters"} or not isinstance(args["filters"], dict):
                raise UnsupportedSample("只支持有名称的筛选组")
            return {"buckets": {key: children(active_rows(docs, expr, self.schema)) for key, expr in args["filters"].items()}}
        if op in {"terms", "multi_terms", "date_histogram"}:
            interval = offset = zone_label = None
            if op == "multi_terms":
                if not isinstance(args["terms"], list) or not 2 <= len(args["terms"]) <= 6:
                    raise UnsupportedSample("样例复合分组须包含 2–6 项")
                fields = [_options(part, {"field"})["field"] for part in args["terms"]]
            else:
                fields = [args.get("sample_hour_field") or args["field"]]
            if not all(isinstance(field, str) and field in self.schema for field in fields):
                raise UnsupportedSample("分组字段未声明")
            include, exclude = args.get("include"), args.get("exclude")
            if any(v is not None and (not isinstance(v, list) or
                  any(type(item) not in {str, int, float, bool} for item in v)) for v in (include, exclude)):
                raise UnsupportedSample("只支持精确分组白名单与排除项")
            if op == "date_histogram":
                if ("calendar_interval" in args) == ("fixed_interval" in args):
                    raise UnsupportedSample("应指定一种已支持的日期粒度")
                interval = (_INTERVALS.get(args["calendar_interval"]) if "calendar_interval" in args
                            else _FIXED_INTERVALS.get(args["fixed_interval"]))
                if interval is None:
                    raise UnsupportedSample("未支持的日期粒度")
                zone = args.get("time_zone", "UTC")
                try:
                    offset = timedelta(minutes=offset_minutes(zone))
                except (ValueError, TypeError) as exc:
                    raise UnsupportedSample("样例日期分组仅支持 UTC 或固定时差") from exc
                zone_label = zone if offset else "Z"
                if args.get("format") is not None:
                    _formatted(datetime(2000, 1, 1), args["format"], zone_label)
            minimum = _bounded_int(args.get("min_doc_count", 1), 0 if op == "date_histogram" else 1)
            groups = defaultdict(list)
            for row in docs:
                domain = [list(dict.fromkeys(_many(_field(row, name, self.schema)))) for name in fields]
                for path in product(*domain):
                    key = path if op == "multi_terms" else path[0]
                    if op == "date_histogram":
                        key = _date_bucket(key, interval, offset)
                    elif op == "terms":
                        if args.get("sample_hour_field"):
                            if not isinstance(key, date):
                                raise UnsupportedSample("小时分布需要日期列")
                            key = key.hour if isinstance(key, datetime) else 0
                        if (include is not None and key not in include) or (exclude is not None and key in exclude):
                            continue
                    groups[key].append(row)
            if not groups and spec.get("aggs"):
                children([])  # Even empty groups must validate their declared sub-queries.
            if op == "date_histogram":
                keys = sorted(key for key, found in groups.items() if len(found) >= minimum)
                if minimum == 0 and keys:
                    current, last = keys[0], keys[-1]
                    keys = []
                    while current <= last and len(keys) < 24:
                        keys.append(current)
                        current = _advance(current, interval)
                return {"buckets": [{"key": _timestamp(key - offset),
                                     "key_as_string": _formatted(key, args.get("format"), zone_label),
                                     **children(groups.get(key, []))} for key in keys[:24]]}
            maximum = min(24, _bounded_int(args.get("size", 10), 1))
            ordered = sorted(({"key": k, **children(rows)} for k, rows in groups.items()
                              if len(rows) >= minimum), key=lambda b: b["key"])
            field, direction = _entries(args.get("order") or {"_count": "desc"})
            if direction not in {"asc", "desc"}:
                raise UnsupportedSample("未知分组排序")
            if field == "_count":
                ordered.sort(key=lambda b: b["doc_count"], reverse=direction == "desc")
            elif field == "_key":
                if direction == "desc":
                    ordered.reverse()
            elif all(isinstance(b.get(field), dict) and b[field].get("value") is not None for b in ordered):
                ordered.sort(key=lambda b: b[field]["value"], reverse=direction == "desc")
            else:
                raise UnsupportedSample("未知分组排序")
            return {"buckets": ordered[:maximum],
                    "sum_other_doc_count": sum(b["doc_count"] for b in ordered[maximum:])}
        if op == "top_hits":
            return {"hits": {"total": {"value": len(docs), "relation": "eq"},
                            "hits": _documents(docs, args.get("_source"), args.get("sort") or [],
                                               _bounded_int(args.get("size", 3), 0), self.schema)}}

        field = args["field"]
        if field == "month_key" and field not in self.schema and op == "cardinality":
            field = self.month_field
        if field not in self.schema:
            raise UnsupportedSample("聚合字段未声明")
        values = [v for row in docs for v in _many(_field(row, field, self.schema))]
        if op == "cardinality":
            return {"value": len(set(values))}
        if op == "value_count":
            return {"value": len(values)}
        if op in {"min", "max"} and values and isinstance(values[0], date):
            value = (min if op == "min" else max)(values)
            return {"value": _timestamp(value), "value_as_string": value.isoformat()}
        values = [_number(v) for v in values]
        if op == "stats":
            return {"count": len(values), "sum": sum(values), "min": min(values, default=None),
                    "max": max(values, default=None), "avg": mean(values) if values else None}
        if op == "range":
            buckets = []
            for r in args["ranges"]:
                _options(r, {"from", "to", "key"})
                lower, upper = r.get("from"), r.get("to")
                bucket = {**r, "key": r.get("key", f"{lower if lower is not None else '*'}-{upper if upper is not None else '*'}")}
                bucket.update(children([row for row in docs if any((lower is None or v >= lower) and (upper is None or v < upper)
                                                                   for v in _many(row.get(field)))]))
                buckets.append(bucket)
            return {"buckets": {item["key"]: item for item in buckets} if args.get("keyed") else buckets}
        if op == "percentiles":
            values.sort()
            calculated = {}
            for p in args.get("percents", [1, 5, 25, 50, 75, 95, 99]):
                if not 0 <= p <= 100:
                    raise UnsupportedSample("分位数超出范围")
                v = (len(values) - 1) * p / 100
                idx = int(v)
                calculated[str(float(p))] = (values[idx] + (v - idx) * (values[min(len(values) - 1, idx + 1)] - values[idx])) if values else None
            return {"values": calculated if args.get("keyed", True) else
                    [{"key": float(k), "value": v} for k, v in calculated.items()]}
        funcs = {"min": min, "max": max, "avg": mean, "sum": sum}
        return {"value": funcs[op](values) if values else 0 if op == "sum" else None}
