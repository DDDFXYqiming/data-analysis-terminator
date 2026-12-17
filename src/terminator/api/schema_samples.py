"""Small, synthetic previews derived from a saved schema, never from imported records."""
from __future__ import annotations

from collections import defaultdict
from contextlib import closing
from datetime import date, datetime, timedelta
from decimal import Decimal
from functools import lru_cache
import json

from terminator.analysis.portable import AnalysisSpec, Dimension, Measure
from terminator.analysis.portable.duckdb import execute_records
from terminator.analysis.portable.query import bind
from terminator.config.schema import MetricDefinition
from terminator.data.dataset import SQL_TYPES

_OLD = {"count_total", "terms_distribution", "terms_nested", "date_histogram", "date_histogram_nested", "stats_range"}
_SUPPORTED = _OLD | {"aggregate","result_projection"}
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
        # Cache only synthetic results. Never hand the same mutable object to two callers.
        return json.loads(_build_cached(key))
    except Exception:  # Shape-safe fallback; no source file, model or network is touched.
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
    schema={k:v for k,v in schema.items() if k in used}
    if not schema:
        # The profile contains only unconditional record counts.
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

    def v(field,kind,i):
        if field==month_field and kind in {"string","text","keyword","integer"}:
            m=(start,previous)[i%2].strftime("%Y%m")
            return int(m) if kind=="integer" else m
        choices=hints[field]
        if choices:
            return choices[i%len(choices)]
        return _samples(kind,(start,previous),i,(aliases.get(field) or field)[:30])

    rows=[tuple(v(k,kind,i) for k,kind in schema.items()) for i in range(_ROWS)]
    result={}
    with closing(duckdb.connect(":memory:",config={"enable_external_access":"false","threads":"1",
             "autoinstall_known_extensions":"false","autoload_known_extensions":"false"})) as db:
        db.execute("CREATE TABLE records ("+", ".join(f"c{i} {SQL_TYPES[kind]}" for i,kind in enumerate(schema.values()))+")")
        db.executemany("INSERT INTO records VALUES ("+", ".join(["?"]*len(schema))+")",rows)
        for m,q in planned:
            try:
                received=execute_records(q,m["id"],schema,db,engine="sample",version=None)
                result[m["id"]]=_normalized(m,received)
            except (ValueError,KeyError,TypeError,AttributeError,duckdb.Error):
                continue
    # A projection only consumes an already-generated upstream result, never a model or live data.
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
