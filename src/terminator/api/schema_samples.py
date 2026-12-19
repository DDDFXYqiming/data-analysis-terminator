"""Small, synthetic previews derived from a saved schema, never from imported records."""
from __future__ import annotations

from collections import defaultdict
from concurrent.futures import Future
from copy import deepcopy
from dataclasses import dataclass
from contextlib import ExitStack, closing
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from functools import lru_cache
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Lock

from terminator.analysis.metrics._query_plan import build_metric_definitions
from terminator.analysis.metrics._registry import get_metric_modules
from terminator.analysis.portable import AnalysisSpec, Dimension, Measure
from terminator.analysis.portable.runtime import build_analysis
from terminator.api.schema_sample_adapters import (
    EMBEDDED_FACTS, EXAMPLE_SUFFIXES as _LETTERS, EXTENSIONS,
    _DEMO_TEXT, _LOCAL, _PORTABLE, _PROJECTION_QUERY, _QUERY,
    auxiliary_example, extension_result, insert_facts, projection_body, query_hints,
    sample_month as _month, snapshot,
)
from terminator.data.query_scope import query_context
from terminator.analysis.portable.duckdb import execute_records, scoped_filters
from terminator.analysis.portable.query import bind
from terminator.config.schema import MetricDefinition
from terminator.data.dataset import SQL_TYPES, connect

_OLD = {"count_total", "terms_distribution", "terms_nested", "date_histogram", "date_histogram_nested", "stats_range"}
_BASE = _OLD | {"aggregate", "result_projection", "date_range", "sample_records", "subcategory_regions"}
# These outputs say something about an actual archived report or an approved
# classification rule. Fabricated evidence would be mistaken for a real check.
_REAL_SOURCES_ONLY = frozenset({"archive_rollforward_series", "classification_review"})
_SUPPORTED = (_BASE | EXTENSIONS) - _REAL_SOURCES_ONLY
_SCOPE = ("field_types", "field_aliases", "target_month", "month_field", "date_field", "timezone", "row_filters", "labels", "province_names", "keyword_subfields")
_ROWS = 24
_MAX_GENERATING = 24
_MAX_WAITERS_PER_KEY = 6
_WAIT_FOR_EXAMPLE_SECONDS = 0.8


@dataclass
class _PendingExample:
    result: Future[str]
    waiters: int = 0


_pending: dict[str, _PendingExample] = {}
_pending_lock = Lock()


def _reuse_or_generate(key: str) -> str:
    """Coalesce same-state misses; never build or wait holding the global lock.

    FastAPI runs preview handlers in threads. A duplicate request only waits
    briefly; under overload return the same safe empty example used on failure.
    No timeout or overload response is stored in the LRU.
    """
    with _pending_lock:
        pending = _pending.get(key)
        leader = pending is None
        if leader:
            if len(_pending) >= _MAX_GENERATING:
                return "{}"
            pending = _PendingExample(Future())
            _pending[key] = pending
        else:
            if pending.waiters >= _MAX_WAITERS_PER_KEY:
                return "{}"
            pending.waiters += 1

    if not leader:
        try:
            return pending.result.result(timeout=_WAIT_FOR_EXAMPLE_SECONDS)
        except TimeoutError:
            return "{}"
        finally:
            with _pending_lock:
                pending.waiters -= 1
    try:
        value = _build_cached(key)
    except BaseException:
        # Even cancellation must wake followers and must not poison the key.
        pending.result.set_result("{}")
        raise
    else:
        pending.result.set_result(value)
        return value
    finally:
        with _pending_lock:
            _pending.pop(key, None)


def from_schema(cfg, unknown):
    data = cfg.get("data") or {}
    if not isinstance(data.get("field_types"), dict) or not data["field_types"]:
        return {}
    items = [{k: v for k, v in m.items() if k not in {
        "prompt", "reason_prompt", "meaning_prompt", "source_path", "feedback_path",
    }} for m in unknown if m.get("module") in _SUPPORTED
             and not (EMBEDDED_FACTS - {"source_path"}) & m.keys()][:160]
    if not items:
        return {}
    try:
        key = json.dumps([{k:data[k] for k in _SCOPE if k in data}, items], ensure_ascii=False, sort_keys=True)
        if len(key)>180_000:
            return {}
        # Decode after the shared wait. Each caller owns its result tree.
        return json.loads(_reuse_or_generate(key))
    except Exception:
        # Example generation must never break a valid canvas response.
        return {}


def _samples(kind, months, index, label):
    slot=(index+index//7) % 4
    if kind in ("date","datetime"):
        day=months[index%len(months)]+timedelta(days=(index//len(months))*2)
        return day if kind=="date" else datetime.combine(day,datetime.min.time())+timedelta(hours=8+slot)
    if kind in {"string","text","keyword"}:
        return f"{label}示例{_LETTERS[slot]}"
    if kind=="string_list":
        return [f"{label}示例{_LETTERS[slot]}"]
    if kind=="integer":
        return (index % 9 + 1) * 7
    if kind in {"number","float"}:
        return (index % 9 + 1) * 4.25
    return bool(index % 3)


def _plan(m, data):
    mid=m["id"]
    module=m["module"]
    if module=="aggregate":
        if m.get("dataset") not in {None,"current"}:
            raise ValueError("不是本期聚合")
        spec=AnalysisSpec.model_validate({k:v for k,v in m.items() if k not in {"module","id","title","desc","inputs","scope"}})
    elif module=="count_total":
        spec=AnalysisSpec(measures=[Measure(key="count",op="count")])
    elif module=="sample_records":
        if m.get("filters"):
            raise ValueError("不模拟 ES 明细过滤表达式")
        _record_fields(m, data["field_types"])
        spec=AnalysisSpec(measures=[Measure(key="count",op="count")])
    elif module=="subcategory_regions":
        if m.get("base_filter"):
            raise ValueError("不模拟 ES 分类过滤表达式")
        dimensions=[Dimension(key="group",field=m.get("field") or "subcategory"),
                    Dimension(key="province",field=m.get("province_field") or "region")]
        if m.get("parent_field"):
            dimensions.append(Dimension(key="parent",field=m["parent_field"]))
        spec=AnalysisSpec(dimensions=dimensions,measures=[Measure(key="count",op="count")])
    elif module=="date_range":
        field=m.get("field") or "timestamp"
        if data["field_types"].get(field) not in {"date","datetime"}:
            raise ValueError("日期范围需要明确的日期字段")
        spec=AnalysisSpec(measures=[Measure(key="count",op="count")])
    else:
        temporal=module in {"date_histogram","date_histogram_nested"}
        field=m.get("field",data.get("date_field","timestamp")) if temporal else m.get("field")
        if not field:
            raise ValueError("缺字段")
        if temporal:
            dimensions=[Dimension(key="group",field=field,grain=_grain(m.get("calendar_interval","day")))]
        else:
            dimensions=[Dimension(key="group",field=field)]
        if module in {"terms_distribution","terms_nested"} and (m.get("base_filter") or m.get("exclude")):
            raise ValueError("不模拟 ES 筛选表达式")
        if module in {"date_histogram_nested","terms_nested"}:
            nesting=("sub_agg",) if module=="date_histogram_nested" else ("sub_agg","sub2_agg")
            for k in nesting:
                group=m.get(k) or {}
                if not group:
                    continue
                kind=group.get("type")
                alias=m.get(k+"_name")
                if (alias is not None and (not isinstance(alias,str) or alias in {"key","key_as_string","doc_count"})):
                    raise ValueError("子分组列名与固定字段冲突")
                if kind not in {"terms","date_histogram"} or group.get("exclude"):
                    raise ValueError("仅支持类型已知的子分组")
                if kind=="date_histogram":
                    grain=_grain(group.get("calendar_interval","month"))
                else:
                    grain=None
                dimensions.append(Dimension(key=k,field=group["field"],grain=grain))
        spec=AnalysisSpec(dimensions=dimensions,measures=[Measure(key="count",op="count")])
    context=data if m.get("scope")!="all" else {k:v for k,v in data.items() if k!="target_month"}
    return bind(spec,{"data_profile":context})


def _record_fields(metric, schema):
    fields=metric.get("fields")
    if not isinstance(fields,list) or not fields or len(fields)>24 or any(
        not isinstance(k,str) or not isinstance(schema.get(k),str) or schema[k] not in SQL_TYPES for k in fields
    ):
        raise ValueError("缺少明细字段定义")
    sorts=list(metric.get("sort") or ())
    for order in sorts:
        if order=="_doc":
            continue
        if not isinstance(order,dict) or len(order)!=1:
            raise ValueError("不模拟 ES 自定义排序")
        name,direction=next(iter(order.items()))
        if (isinstance(direction,dict) and set(direction)=={"order"}):
            direction=direction["order"]
        if not isinstance(schema.get(name),str) or schema[name] not in SQL_TYPES or schema[name]=="string_list" or direction not in ("asc","desc"):
            raise ValueError("不模拟 ES 自定义排序")
    return fields, sorts


def _record_reply(metric,query,schema,db):
    requested, sorts=_record_fields(metric,schema)
    names={name:f"c{i}" for i,name in enumerate(schema)}
    filters,values=scoped_filters(query,names)
    where=(" WHERE "+" AND ".join(filters)) if filters else ""
    ordering=[]
    for order in sorts:
        if order=="_doc":
            ordering.append("rowid")
            break
        name,direction=next(iter(order.items()))
        if isinstance(direction,dict):
            direction=direction["order"]
        ordering.append(f"{names[name]} {'ASC' if direction=='asc' else 'DESC'} NULLS LAST")
    ordering.append("rowid")
    limit=min(_ROWS,max(0,int(metric.get("size",50))))
    count=db.execute("SELECT count(*) FROM records"+where,values).fetchone()[0]
    if not count:
        raise ValueError("示例无匹配")
    selected=", ".join(names[k] for k in requested)
    records=db.execute(f"SELECT {selected} FROM records{where} ORDER BY {', '.join(ordering)} LIMIT ?",[*values,limit]).fetchall()
    return {"hits":{"total":{"value":count},"hits":[{"_source":dict(zip(requested,row))} for row in records]}}


def _region_reply(metric,result):
    groups=defaultdict(list)
    with_parent=bool(metric.get("parent_field"))
    for row in result["items"]:
        leaf=row["group"]
        parent=row.get("parent")
        if leaf is None or (with_parent and parent is None):
            continue
        groups[(parent,leaf) if with_parent else leaf].append(row)
    buckets=[]
    size=min(_ROWS,max(1,int(metric.get("size",15))))
    province_size=min(_ROWS,max(1,int(metric.get("province_size",10)),int(metric.get("top_n",3))))
    for key,part in groups.items():
        provinces=sorted(
            [{"key":r["province"],"doc_count":r["count"]} for r in part if r["province"] is not None],
            key=lambda b:(-b["doc_count"],str(b["key"])),
        )
        buckets.append({"key":key,"doc_count":sum(r["count"] for r in part),"by_province":{"buckets":provinces[:province_size]}})
    buckets.sort(key=lambda b:(-b["doc_count"],str(b["key"])))
    return {"aggregations":{metric["id"]:{"buckets":buckets[:size]}}}


def _period(value):
    when=value if isinstance(value,datetime) else datetime.combine(value,datetime.min.time())
    when=when.replace(tzinfo=timezone.utc) if when.tzinfo is None else when
    return {"value":int(when.timestamp()*1000),"value_as_string":when.isoformat().replace("+00:00","Z")}


def _normalized(m, result):
    from terminator.analysis.metrics._registry import metric_module

    mid=m["id"]
    module=m["module"]
    if not result["total"]:
        raise ValueError("示例无匹配")
    if module=="aggregate":
        definition=MetricDefinition(id=mid,module=module,params=m,inputs={})
        return metric_module(module).normalize(definition,result,{})
    if module=="count_total":
        reply={"hits":{"total":{"value":result["total"]}}}
    elif module in {"date_histogram","date_histogram_nested","terms_distribution","terms_nested"}:
        reply={"hits":{"total":{"value":result["total"]}},"aggregations":{mid:{"buckets":_buckets(m,result)}}}
    elif module=="subcategory_regions":
        reply=_region_reply(m,result)
    else:
        values=[(float(r["group"]),r["count"]) for r in result["items"] if isinstance(r["group"],(int,float,Decimal))]
        if not values:
            raise ValueError("示例无法提供数值统计")
        count=sum(n for _,n in values)
        value=sum(v*n for v,n in values)
        definition={"count":count,"sum":value,"min":min(v for v,_ in values),"max":max(v for v,_ in values),"avg":value/count}
        buckets=[]
        for spec in m.get("ranges",[])[:12]:
            a,b=spec.get("from"),spec.get("to")
            n=sum(n for v,n in values if (a is None or v>=a) and (b is None or v<b))
            buckets.append({**spec,"key":spec.get("key",f"{a if a is not None else '*'}-{b if b is not None else '*'}"),"doc_count":n})
        reply={"aggregations":{m.get("stats_name",f"{mid}_stats"):definition,m.get("bucket_name",f"{mid}_bucket"):{"buckets":buckets}}}
    definition=MetricDefinition(id=mid,module=module,params=m,inputs={})
    return metric_module(module).normalize(definition,reply,{})


def _grain(value):
    return {"1d":"day","1w":"week","1M":"month","1q":"quarter","1y":"year"}.get(value,value)


def _buckets(metric, result):
    keys=["group"]+[d["key"] for d in result["dimensions"]][1:]

    def at(rows,depth):
        key=keys[depth]
        groups=defaultdict(list)
        for row in rows:
            if row[key] is not None:
                groups[row[key]].append(row)
        d=result["dimensions"][depth]
        date_buckets=bool(d.get("grain"))
        ordered=[(group,sum(row["count"] for row in part),part) for group,part in groups.items()]
        if date_buckets:
            ordered.sort(key=lambda record:str(record[0]))
        else:
            ordered.sort(key=lambda record:(-record[1],str(record[0])))
            size=(metric if depth==0 else metric.get(key,{})).get("size",24)
            ordered=ordered[:max(1,min(24,int(size)))]
        items=[]
        for group,count,part in ordered:
            item={"key":group,"doc_count":count}
            if date_buckets:
                item["key_as_string"]=group
            if depth+1<len(keys):
                child=keys[depth+1]
                name=metric.get(child+"_name") or ("inner" if depth==0 else "inner2")
                item[name]={"buckets":at(part,depth+1)}
            items.append(item)
        return items

    return at(result["items"],0)


@lru_cache(maxsize=16)
def _build_cached(key):
    import duckdb

    data,items=json.loads(key)
    if data.get("target_month"):
        # A selected period declares the synthetic scope even on older ES
        # profiles whose month bookkeeping column is absent from field_types.
        data["field_types"].setdefault(data.get("month_field") or "data_month", "keyword")
    keyword_aliases = {}
    for field in data.get("keyword_subfields") or ():
        if not isinstance(field, str) or data["field_types"].get(field) not in {"keyword", "string", "text"}:
            continue
        alias = field + ".keyword"
        if alias not in data["field_types"]:
            data["field_types"][alias] = "keyword"
            keyword_aliases[alias] = field
    schema={k:v for k,v in data["field_types"].items() if isinstance(v,str) and v in SQL_TYPES}
    if not schema or len(schema)>128:
        return "{}"
    aliases={v:k for k,v in (data.get("field_aliases") or {}).items() if isinstance(v,str) and isinstance(k,str)}
    planned=[]
    for m in items:
        if m["module"] not in _BASE or m["module"]=="result_projection" or m.get("inputs"):
            continue
        try:
            planned.append((m,_plan(m,data)))
        except (ValueError,KeyError,TypeError):
            continue
    planned_ids = {m["id"] for m, _ in planned}
    extension = [m for m in items if m["module"] not in _BASE or
                 m["id"] not in planned_ids and m["module"] in _PROJECTION_QUERY]
    if not planned and not extension and not any(m["module"]=="result_projection" for m in items):
        return "{}"
    used=set().union(*(q.fields for _,q in planned))
    for m,_ in planned:
        if m["module"]=="sample_records":
            fields, sorts=_record_fields(m,schema)
            used.update(fields)
            used.update(next(iter(order)) for order in sorts if isinstance(order,dict))
        elif m["module"]=="date_range":
            used.add(m.get("field") or "timestamp")
    full_schema = schema
    scope_contexts = {}
    definitions = {}
    cached_bodies = {}
    extended_plans = {}
    modules = get_metric_modules() if extension else {}
    start = _month(data)
    following = (start.replace(day=28) + timedelta(days=4)).replace(day=1)
    for m in extension:
        mid = m["id"]
        try:
            definition = build_metric_definitions([m])[mid]
            module = modules[definition.module]
            if (EMBEDDED_FACTS & definition.params.keys()) - ({"source_path"} if m["module"] == "history_compare" else set()):
                continue
            # Dates and declared labels are configuration. Source paths, real
            # counts, model/client settings and dataset IDs are not provided.
            semantic_profile = dict(data)
            if m.get("scope") == "all":
                semantic_profile.pop("target_month", None)
            ctx = query_context(None, None, semantic_profile, "schema-example")
            ctx.update(data_profile=semantic_profile, skip_llm=True)
            if m["module"] in _PORTABLE:
                # Calendar builders need a stable as-of date, not today's date,
                # so the same draft is identical across refreshes.
                if m["module"].startswith("calendar_") and not definition.params.get("calendar_as_of"):
                    definition = MetricDefinition(id=mid, module=m["module"], inputs=definition.inputs,
                                                  params={**definition.params, "calendar_as_of": following.isoformat()})
                spec = build_analysis(module, definition, ctx)
                if spec is not None:
                    if spec.limit is None or spec.limit > _ROWS:
                        spec = spec.model_copy(update={"limit": _ROWS})
                    q = bind(spec, {"data_profile": semantic_profile},
                             preserve_measure_values=getattr(module, "EXACT_RESULT_VALUES", False))
                    used.update(q.fields)
                    extended_plans[mid] = q
            elif m["module"] in _QUERY | _DEMO_TEXT | _PROJECTION_QUERY:
                if m["module"] not in {"topic_assessment", "low_volume_catalog", "history_compare"} and not definition.inputs:
                    cached_bodies[mid] = projection_body(definition, module.build_query(definition, ctx), full_schema)
            scope_contexts[mid] = ctx
            definitions[mid] = definition
        except (ValueError, KeyError, TypeError, ArithmeticError, AttributeError, RuntimeError):
            continue

    schema={k:v for k,v in schema.items() if k in used}
    if not schema:
        schema={"_sample_row":"integer"}
    hints={k:[] for k in full_schema}
    for q in [q for _, q in planned] + list(extended_plans.values()):
        for p in q.where:
            if p.field not in hints or p.op not in {"eq","in"}:
                continue
            for v in p.values[:4]:
                if v not in hints[p.field] and len(hints[p.field])<4:
                    hints[p.field].append(v)
    previous=(start-timedelta(days=1)).replace(day=1)
    month_field=data.get("month_field") or "data_month"
    month_style = "%Y-%m" if "-" in str(data.get("target_month") or "") else "%Y%m"
    pivot_fields = {m.get(key) for m in extension if m["module"] == "pivot_matrix"
                    for key in ("pivot_row_field", "pivot_column_field")}
    events = {}
    weekday = {}
    for metric in extension:
        if metric["module"] == "time_slot_distribution":
            day = metric.get("day_field") or data.get("date_field")
            tag = metric.get("weekday_field") or "weekday_name"
            tag = keyword_aliases.get(tag, tag)
            if full_schema.get(day) in {"date", "datetime"} and full_schema.get(tag) in {"keyword", "string", "text"}:
                names = metric.get("weekday_names")
                if not isinstance(names, list) or len(names) != 7 or not all(isinstance(n, str) for n in names):
                    names = list("一二三四五六日")
                    names = [f"周{n}" for n in names]
                weekday.setdefault(tag, (day, names))
        if metric["module"] not in {"entry_channel_funnel", "event_retention"}:
            continue
        stamp, kind = metric.get("event_time_field"), metric.get("event_action_field")
        if full_schema.get(stamp) != "datetime" or full_schema.get(kind) not in {"keyword", "string", "text"}:
            continue
        labels = (metric.get("event_steps") if metric["module"] == "entry_channel_funnel"
                  else [metric.get("register_event"), metric.get("retained_event")])
        if not isinstance(labels, list) or not 2 <= len(labels) <= 8 or not all(
                isinstance(label, str) and 0 < len(label) <= 80 for label in labels):
            continue
        for key, role in ((stamp, "stamp"), (kind, "action"),
                          (metric.get("event_entity_field"), "key"), (metric.get("entry_channel_field"), "channel")):
            if key in full_schema and key != month_field:
                events.setdefault(key, (role, labels))
    # Parent/child/province should not all follow the same label rotation.
    province_fields={m.get("province_field") or "region" for m,_ in planned if m["module"]=="subcategory_regions"}

    def v(field,kind,i):
        if kind == "integer" and (field == "hour" or field.endswith("_hour")):
            return 8 + (i // 2) % 12
        if field == data.get("date_field") and kind in {"keyword", "string", "text"}:
            return ((start, previous)[i % 2] + timedelta(days=i // 2 * 2)).isoformat()
        if field==month_field and kind in {"string","text","keyword","integer"}:
            order_month = (start,previous)[i%2]
            return int(order_month.strftime("%Y%m")) if kind=="integer" else order_month.strftime(month_style)
        if event := events.get(field):
            role, labels = event
            group, stage = divmod(i // 2, len(labels))
            if role == "action":
                return labels[stage]
            if role == "stamp":
                when = (start, previous)[i % 2] + timedelta(days=group)
                return datetime.combine(when, datetime.min.time()) + timedelta(hours=8, minutes=10 * stage)
            if kind in {"keyword", "text", "string"}:
                return f"{(aliases.get(field) or field)[:30]}示例{_LETTERS[group % 4]}"
            if role == "key" and kind in {"integer", "number", "float"}:
                return group + 1 + (i % 2) * 20
        choices=hints[field]
        if choices:
            return choices[(i//2) % len(choices)] if (i//2) % 4 != 3 else _samples(kind,(start,previous),i,(aliases.get(field) or field)[:30])
        index=i+i//4 if field in province_fields and kind in {"string","text","keyword"} else i
        label = (aliases.get(field) or field)[:30]
        if kind in {"string", "keyword", "text"} and field in pivot_fields:
            return f"{label}示例{_LETTERS[(i + i // 7) % 3]}"
        return _samples(kind,(start,previous),index,label)

    if extension:
        for body in cached_bodies.values():
            query_hints(body, full_schema, hints)
    # An exact keyword subfield is another view of the same source value.
    # Seed its declared filters on the source field before copying the value.
    for alias, original in keyword_aliases.items():
        choices = hints[original]
        for value in hints[alias]:
            if value not in choices and len(choices) < 4:
                choices.append(value)
    facts = [{k:v(k,kind,i) for k,kind in full_schema.items()} for i in range(_ROWS)]
    for row in facts:
        for k, (day, labels) in weekday.items():
            row[k] = labels[row[day].weekday()]
        for alias, original in keyword_aliases.items():
            row[alias] = row[original]
    result={}
    with ExitStack() as stack:
        db = primary = folder = None
        local_definitions = [d for d in definitions.values() if d.module in _LOCAL]
        if local_definitions:
            try:
                # One materialized source serves both analysis plans and the
                # existing direct snapshot readers. A read-only anchor keeps
                # DuckDB from reopening the same store for each direct lookup.
                folder = Path(stack.enter_context(TemporaryDirectory(prefix="dat-schema-example-")))
                primary = snapshot(folder / "primary.duckdb", full_schema, facts)
                db = stack.enter_context(closing(connect(primary.path)))
                schema = full_schema
            except (OSError, duckdb.Error, ValueError, AttributeError):
                # The store is optional: typed in-memory plans and fake ES
                # projections still work when a snapshot cannot be materialized.
                primary = None
        if db is None:
            db = stack.enter_context(closing(duckdb.connect(":memory:", config={
                "enable_external_access": "false", "threads": "1",
                "autoinstall_known_extensions": "false", "autoload_known_extensions": "false",
            })))
            rows = [tuple(row.get(k, i + 1) for k in schema) for i, row in enumerate(facts)]
            insert_facts(db, schema, rows)
        computed = {}
        def calculate(q, mid):
            # Share one execution for identical pick-limits, scopes and bindings
            # in the archive. Result identity stays with the configured metric.
            signature = (q.spec.model_dump_json(), q.where, q.timezone, q.preserve_measure_values)
            if signature not in computed:
                computed[signature] = execute_records(q, mid, schema, db, engine="sample", version=None)
            return {**deepcopy(computed[signature]), "id": mid}

        if primary is not None:
            for i, definition in enumerate(local_definitions):
                mid = definition.id
                scope_contexts[mid]["snapshot"] = primary
                try:
                    aux = auxiliary_example(definition, full_schema, facts, folder / f"aux-{i}.duckdb")
                    if aux:
                        scope_contexts[mid]["aux_snapshot"] = aux
                except (OSError, ValueError, KeyError, TypeError, duckdb.Error):
                    continue
        for m,q in planned:
            try:
                if m["module"]=="sample_records":
                    from terminator.analysis.metrics.standalone.sample_records import Module
                    definition=MetricDefinition(id=m["id"],module=m["module"],params=m)
                    result[m["id"]]=Module().normalize(definition,_record_reply(m,q,schema,db),{})
                    continue
                if m["module"]=="date_range":
                    names={name:f"c{i}" for i,name in enumerate(schema)}
                    column=names[m.get("field") or "timestamp"]
                    filters, values=scoped_filters(q,names)
                    where=(" WHERE "+" AND ".join(filters)) if filters else ""
                    first,last=db.execute(f"SELECT min({column}), max({column}) FROM records{where}",values).fetchone()
                    if first is None:
                        raise ValueError("示例无日期")
                    result[m["id"]]={"id":m["id"],"period_min":_period(first),"period_max":_period(last)}
                    continue
                result[m["id"]]=_normalized(m,calculate(q,m["id"]))
            except (ValueError,KeyError,TypeError,AttributeError,duckdb.Error):
                continue
        for m in items:
            if m["module"] == "result_projection":
                try:
                    definitions.update(build_metric_definitions([m]))
                except (ValueError, KeyError, TypeError):
                    continue
        pending = dict(definitions)
        while pending:
            made = False
            for mid, definition in list(pending.items()):
                if not all(value in result for value in definition.inputs.values()):
                    continue
                inputs = {k: result[v] for k, v in definition.inputs.items()}
                try:
                    value = extension_result(definition, scope_contexts.get(mid, {}), inputs, facts, full_schema,
                                       calculate, extended_plans.get(mid), cached_bodies)
                    if value is not None:
                        result[mid] = value
                        made = True
                except (ValueError, KeyError, TypeError, AttributeError, ArithmeticError, RuntimeError, duckdb.Error):
                    pass
                del pending[mid]
            if not made:
                break
    return json.dumps(result,ensure_ascii=False,default=_json_value)



def _json_value(value):
    if isinstance(value, (date,datetime)):
        return value.isoformat()
    if isinstance(value, Decimal):
        return float(value)
    raise TypeError("unexpected preview example value")
