"""Bounded exact row transfer for data-source migration; no implicit widening."""
from __future__ import annotations

import hashlib
import json
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path

from terminator.analysis.portable.definition import decimal_value, instant
from terminator.analysis.portable.duckdb import projected_batches
from terminator.analysis.portable.elasticsearch import _filter
from terminator.analysis.portable.query import primary_query
from terminator.data import dataset
from terminator.data.es_client import exact_hit_count, scroll_pages
from terminator.data.revisions import index_revision

MAX_ROWS = 100_000
MAX_BYTES = 64 * 1024**2
_DEST_TYPES = {"keyword": "keyword", "string": "keyword", "boolean": "boolean", "integer": "integer",
               "date": "date", "datetime": "date", "number": "double", "float": "double"}
_SOURCE_TYPES = {**{k: {v} for k,v in _DEST_TYPES.items()},
                 "integer": {"byte","short","integer","long"},
                 "number": {"double","float","half_float","scaled_float","integer","long"},
                 "float": {"double","float","half_float","scaled_float"},
                 "keyword": {"keyword", "constant_keyword"}}


def mapping_for(schema: dict[str,str], transaction: str):
    return {"dynamic": "strict", "_meta": {"dat_migration": transaction},
            "properties": {k: {"type": _DEST_TYPES[v]} for k,v in schema.items()}}


def validate_mapping(es, index: str, schema: dict[str,str], *, exact_dates: tuple[str, ...] = ()):
    if any(schema.get(name) != "date" for name in exact_dates):
        raise ValueError("迁移未锁定已声明的纯日期列；请重新预检")
    mapping = es.indices.get_mapping(index=index, expand_wildcards="none")
    if set(mapping) != {index}:
        raise ValueError("读取仅限一个真实索引，不能把别名作为迁移来源")
    result = mapping[index]["mappings"]
    if (result.get("_source") or {}).get("enabled") is False or (result.get("_source") or {}).get("mode"):
        raise ValueError("无法确认索引原始值，不能迁移")
    props = result.get("properties", {})
    for name, kind in schema.items():
        rule = props.get(name, {})
        if name in exact_dates and rule != {"type": "date"}:
            raise ValueError(f"月度字段「{name}」须使用 Elasticsearch 默认 date 映射；自定义格式或映射不迁移")
        if (rule.get("type") not in _SOURCE_TYPES[kind] or rule.get("index") is False
                or rule.get("doc_values") is False or {"normalizer", "null_value", "script", "copy_to"} & rule.keys()):
            raise ValueError(f"字段「{name}」缺失或旧映射不能保证相同语义，未复制")


def convert(value, kind: str, timezone: str):
    if value is None:
        return None
    if kind in {"keyword", "string"} and isinstance(value,str):
        # Values exceeding Lucene's maximum term size are not exact on ES.
        if len(value.encode()) > 10_000:
            raise ValueError("文本内容超过可跨引擎安全复制的长度")
        return value
    if kind == "boolean" and type(value) is bool:
        return value
    if kind == "integer" and type(value) is int and -(2**31) <= value < 2**31:
        return value
    if kind in {"number","float"} and isinstance(value,(Decimal,int,float)) and type(value) is not bool:
        out = decimal_value(value)
        if Decimal(str(float(out))) != out:
            raise ValueError("有数值超过 ES 与 DuckDB 之间可精确传递的精度")
        return out
    if kind == "date":
        if type(value) is date:
            return value
        if isinstance(value,str):
            candidate = date.fromisoformat(value)
            if candidate.isoformat() == value:
                return candidate
    if kind == "datetime":
        if isinstance(value, datetime):
            raw = value.isoformat()
        elif isinstance(value, str):
            raw = value
        else:
            raise ValueError("发现非标准日期时间值，未复制")
        result = instant(raw, timezone)
        if result.microsecond % 1000:
            raise ValueError("日期时间精度超过可跨引擎保留的毫秒")
        return result
    raise ValueError(f"有值不符合已保存的字段类型 {kind}，未自动转换")


def transported(row, schema, timezone):
    return {key: convert(row.get(key),kind,timezone) for key,kind in schema.items()}


def serial(value):
    if isinstance(value, datetime):
        return value.isoformat() + "Z" if value.tzinfo is None else value.isoformat()
    if isinstance(value, Decimal):
        return float(value)
    if isinstance(value, (date,datetime)):
        return value.isoformat()
    raise TypeError(type(value).__name__)


def check_local_dates(snap, exact_dates: tuple[str, ...]) -> None:
    if any(snap.schema.get(name) != "date" for name in exact_dates):
        raise ValueError("本地快照的月度字段不是已声明的纯日期；请核对实际数据列")


def read_rows(*, owner: Path, data: dict, schema: dict[str,str], es=None, index: str | None=None,
              guard=lambda:None, exact_dates: tuple[str, ...] = ()):
    scope = primary_query({"data_profile": data})
    if es is None:
        snap=dataset.current(owner,data)
        check_local_dates(snap, exact_dates)
        parts=projected_batches(snap,list(schema),scope,limit=MAX_ROWS+1)
        for packet in parts:
            guard()
            yield from (transported(dict(zip(schema,row[:-1],strict=True)),schema,"UTC") for row in packet)
        return
    validate_mapping(es,index,schema,exact_dates=exact_dates)
    before=index_revision(es,index)
    if before is None:
        raise ValueError("无法核对 Elasticsearch 的确切版本")
    pages=scroll_pages(es,index,{"query":_filter(scope),"size":1000,"sort":["_doc"],
                               "track_total_hits":True,"_source":list(schema)})
    try:
        for page in pages:
            guard()
            hits=page["hits"]
            total=exact_hit_count(hits)
            if total is None or total>MAX_ROWS:
                raise ValueError("当前范围超过精确迁移上限或行数无法核实")
            for hit in hits["hits"]:
                yield transported(hit["_source"],schema,"UTC")
    finally:
        pages.close()
    if index_revision(es,index)!=before:
        raise ValueError("索引在读取期间发生写入，不能将混合版本迁移")


def prove(rows, identity):
    count=0
    size=0
    keys=set()
    fingerprints=[]
    recorded=[]
    for row in rows:
        count+=1
        if count>MAX_ROWS:
            raise ValueError("达到 100,000 行上限，未写入目标")
        key=tuple(row[k] for k in identity)
        if any(v is None or isinstance(v,str) and not v.strip() for v in key) or key in keys:
            raise ValueError("出现空或重复记录标识，未写入目标")
        keys.add(key)
        line=json.dumps(row,sort_keys=True,ensure_ascii=False,separators=(",",":"),default=serial).encode()
        size+=len(line)
        if size>MAX_BYTES:
            raise ValueError("达到 64 MiB 迁移上限，未写入目标")
        fingerprints.append(hashlib.sha256(line).digest())
        recorded.append(row)
    sums=hashlib.sha256(b"".join(sorted(fingerprints))).hexdigest()
    return recorded,sums
