"""Explicit local distinct-count modes. The sampled result is never used implicitly."""
from __future__ import annotations

from hashlib import blake2b
from heapq import heappush, heapreplace

from terminator.analysis.metrics.standalone.contributions import docs
from terminator.logger import get_logger
from terminator.data.link_sources import primary_query, snapshot_rows

MIN_SAMPLE = 128
MAX_SAMPLE = 16_384
DEFAULT_SAMPLE = 2_048
_HASH_RANGE = 1 << 128
logger = get_logger(__name__)

LABELS = {
    "distinct": "不同值数", "mode": "去重口径", "capacity": "纳入样本上限", "validRows": "有效行",
    "skippedRows": "空值行", "sampled": "实际抽样", "engine": "数据引擎",
}


def estimate(records, field, capacity):
    """128-bit BLAKE2b bottom-k (KMV) with a bounded heap and membership set."""
    heap: list[int] = []
    retained: set[int] = set()
    overflow = False
    valid = skipped = 0
    for _, row in records:
        value = row[field]
        if value is None or isinstance(value, str) and not value.strip():
            skipped += 1
            continue
        valid += 1
        # The schema fixes the field's type. repr preserves exact Python str and
        # int identities; normalize the two representations of floating-point zero.
        if isinstance(value, float) and not value:
            value = 0.0
        key = int.from_bytes(blake2b(repr(value).encode("utf-8"),digest_size=16,person=b"DAT-KMV-v1").digest(),"big")
        if key in retained:
            continue
        if len(retained)<capacity:
            heappush(heap,-key)
            retained.add(key)
        else:
            overflow = True
            if key < -heap[0]:
                removed = -heapreplace(heap,-key)
                retained.remove(removed)
                retained.add(key)
    if not overflow:
        return len(retained),valid,skipped,False
    # Rank-k hash mapped to (0,1]; round from integer arithmetic, then clamp to
    # the independently known valid row count (never a claim about accuracy).
    r = -heap[0] + 1
    result = ((capacity-1)*_HASH_RANGE+r//2)//r
    return min(valid,max(capacity,result)),valid,skipped,True


def count_exact(records, field):
    seen=set()
    valid=skipped=0
    for _, row in records:
        key=row[field]
        if key is None or isinstance(key,str) and not key.strip():
            skipped+=1
        else:
            valid+=1
            seen.add(key)
    return len(seen),valid,skipped,False


class ExplicitDistinct:
    module="explicit_distinct"
    DIRECT_LOCAL_ACCESS=True
    PARAM_SCHEMA={
        "distinct_field":docs("string","单个去重字段（不估算联合键）",True),
        "distinct_mode":docs("enum","选择精确统计或显式估算",default="exact",options=["exact","estimated"]),
        "distinct_capacity":docs("integer","估算样本容量 128–16384，容量越大占用内存越多"),
    }
    PARAM_KEYS=tuple(PARAM_SCHEMA)

    def build_query(self,definition,context):
        return None

    def normalize(self,definition,response,context):
        p=definition.params
        query=primary_query(context)
        field=p.get("distinct_field")
        if not isinstance(field,str) or field not in query.types or query.types[field] not in {"integer","float","number","keyword","string","date","datetime","boolean"}:
            raise ValueError("请选择一个受支持的当前方案字段；联合键请使用现有精确统计")
        mode=p.get("distinct_mode","exact")
        if mode not in {"exact","estimated"}:
            raise ValueError("请选择精确统计或显式估算")
        capacity=p.get("distinct_capacity")
        if mode=="estimated" and capacity is None:
            capacity=DEFAULT_SAMPLE
        if capacity is not None and (type(capacity) is not int or not MIN_SAMPLE <= capacity <= MAX_SAMPLE):
            raise ValueError("样本容量必须是 128–16384 的整数，未替换为默认值")
        if mode=="exact" and capacity is not None:
            raise ValueError("精确模式不使用样本容量，请清除估算参数")
        snap=context.get("snapshot")
        if snap is None:
            return dict(status="missing_source",scopeSeries=True,scope="主数据没有有效版本",rows=[])
        rows=snapshot_rows(snap,[field],query)
        approximate=mode=="estimated"
        value,valid,skipped,sampled=estimate(rows,field,capacity) if approximate else count_exact(rows,field)
        caption=f"本地主表 v{snap.version} · 单字段不同值，排除空值 {skipped} 行。"
        marker="估算" if approximate else "精确"
        if approximate:
            caption+=f" 估算：{value}（DuckDB 当前范围 + KMV，样本容量 {capacity}）。容量不是误差上界；计算值可与精确值不同。"
        else:
            caption+=f" 精确：{value}。"
        logger.info("analysis distinct engine=duckdb version=%d mode=%s capacity=%s valid=%d skipped=%d sampled=%s result=%d",
                    snap.version, mode, capacity, valid, skipped, sampled, value)
        row=dict(distinct=value,mode=marker,capacity=capacity,validRows=valid,skippedRows=skipped,sampled=sampled,engine="DuckDB")
        return dict(status="ok",scopeSeries=True,scope=caption,labels=LABELS,rows=[row],approximate=approximate,
                    distinct=value,capacity=capacity,validRows=valid,skippedRows=skipped,mode=marker)
