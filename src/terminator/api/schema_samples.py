"""Small, synthetic previews derived from a saved schema, never from imported records."""
from __future__ import annotations

from collections import defaultdict
from contextlib import closing
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from functools import lru_cache
import json

from terminator.analysis.portable import AnalysisSpec, Dimension, Measure
from terminator.analysis.portable.duckdb import execute_records, scoped_filters
from terminator.analysis.portable.query import bind
from terminator.config.schema import MetricDefinition
from terminator.data.dataset import SQL_TYPES

_OLD = {"count_total", "terms_distribution", "terms_nested", "date_histogram", "date_histogram_nested", "stats_range"}
_SUPPORTED = _OLD | {"aggregate", "result_projection", "date_range", "sample_records", "subcategory_regions"}
_SCOPE = ("field_types", "field_aliases", "target_month", "month_field", "date_field", "timezone", "row_filters")
_ROWS = 24
_LETTERS = "甲乙丙丁"


def from_schema(cfg, unknown):
    data = cfg.get("data") or {}
    if not isinstance(data.get("field_types"), dict) or not data["field_types"]:
        return {}
    items = [m for m in unknown if m.get("module") in _SUPPORTED
             and (m.get("module")=="result_projection" or not m.get("inputs"))][:160]
    if not items:
        return {}
    try:
        key = json.dumps([{k:data[k] for k in _SCOPE if k in data}, items], ensure_ascii=False, sort_keys=True)
        if len(key)>180_000:
            return {}
        return json.loads(_build_cached(key))
    except Exception:
        return {}


def _month(data):
    try:
        text=str(data.get("target_month") or "").replace("-","")
        return date(int(text[:4]),int(text[4:6]),1)
    except ValueError:
        return date(2026,6,1)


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
        return Decimal(index % 9 + 1)*Decimal("4.25")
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
        return result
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
    schema={k:v for k,v in data["field_types"].items() if isinstance(v,str) and v in SQL_TYPES}
    if not schema or len(schema)>128:
        return "{}"
    aliases={v:k for k,v in (data.get("field_aliases") or {}).items() if isinstance(v,str) and isinstance(k,str)}
    planned=[]
    for m in items:
        if m["module"]=="result_projection":
            continue
        try:
            planned.append((m,_plan(m,data)))
        except (ValueError,KeyError,TypeError):
            continue
    if not planned:
        return "{}"
    used=set().union(*(q.fields for _,q in planned))
    for m,_ in planned:
        if m["module"]=="sample_records":
            fields, sorts=_record_fields(m,schema)
            used.update(fields)
            used.update(next(iter(order)) for order in sorts if isinstance(order,dict))
        elif m["module"]=="date_range":
            used.add(m.get("field") or "timestamp")
    schema={k:v for k,v in schema.items() if k in used}
    if not schema:
        schema={"_sample_row":"integer"}
    hints={k:[] for k in schema}
    for _,q in planned:
        for p in q.where:
            if p.field not in hints or p.op not in {"eq","in"}:
                continue
            for v in p.values[:4]:
                if v not in hints[p.field] and len(hints[p.field])<4:
                    hints[p.field].append(v)
    start=_month(data)
    previous=(start-timedelta(days=1)).replace(day=1)
    month_field=data.get("month_field") or "data_month"
    # Parent/child/province should not all follow the same label rotation.
    province_fields={m.get("province_field") or "region" for m,_ in planned if m["module"]=="subcategory_regions"}

    def v(field,kind,i):
        if field==month_field and kind in {"string","text","keyword","integer"}:
            m=(start,previous)[i%2].strftime("%Y%m")
            return int(m) if kind=="integer" else m
        choices=hints[field]
        if choices:
            return choices[i%len(choices)]
        index=i+i//4 if field in province_fields and kind in {"string","text","keyword"} else i
        return _samples(kind,(start,previous),index,(aliases.get(field) or field)[:30])

    rows=[tuple(v(k,kind,i) for k,kind in schema.items()) for i in range(_ROWS)]
    result={}
    with closing(duckdb.connect(":memory:",config={"enable_external_access":"false","threads":"1",
             "autoinstall_known_extensions":"false","autoload_known_extensions":"false"})) as db:
        db.execute("CREATE TABLE records ("+", ".join(f"c{i} {SQL_TYPES[kind]}" for i,kind in enumerate(schema.values()))+")")
        db.executemany("INSERT INTO records VALUES ("+", ".join(["?"]*len(schema))+")",rows)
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
                received=execute_records(q,m["id"],schema,db,engine="sample",version=None)
                result[m["id"]]=_normalized(m,received)
            except (ValueError,KeyError,TypeError,AttributeError,duckdb.Error):
                continue
    pending={m["id"]:m for m in items if m["module"]=="result_projection"}
    while pending:
        made=False
        for mid,m in list(pending.items()):
            inputs=m.get("inputs")
            source=inputs.get("source") if isinstance(inputs,dict) and set(inputs)=={"source"} else None
            if not isinstance(source,str) or source not in result:
                continue
            from terminator.analysis.metrics.standalone.result_projection import Module
            definition=MetricDefinition(id=mid,module=m["module"],params=m,inputs=inputs)
            try:
                result[mid]=Module().normalize(definition,{},{"metric_inputs":{"source":result[source]}})
                made=True
            except (ValueError,KeyError,TypeError):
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
