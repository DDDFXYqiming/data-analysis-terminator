"""Build an isolated derived column from a fixed snapshot, without changing its source."""
from __future__ import annotations

import re
from collections import Counter

from terminator.analysis.metrics.standalone.contributions import docs
from terminator.data.link_sources import primary_query, scalar, snapshot_rows

_OUTPUT = re.compile(r"^[A-Za-z_\u3400-\u9fff][A-Za-z0-9_\u3400-\u9fff]{0,37}$")
_RESERVED = {"original","sourceRow","changed","count","rule","__proto__","constructor","prototype"}


def output_key(raw):
    if not isinstance(raw,str) or not _OUTPUT.fullmatch(raw) or raw in _RESERVED:
        raise ValueError("清洗后的新列名须是 1–38 个中英文、数字或下划线，且不能与内置列重名")
    return raw


def aliases(raw):
    if raw is None or raw == "":
        return {}
    if not isinstance(raw,str) or len(raw)>12_000:
        raise ValueError("映射请每行填写「别名 => 标准值」，总长不超过 12,000 字符")
    pairs={}
    for i,line in enumerate(raw.splitlines(),1):
        if not line.strip():
            continue
        k,sep,v=line.partition("=>")
        k,v=k.strip(),v.strip()
        if not sep or not k or not v or "=>" in v or len(k)>160 or len(v)>160:
            raise ValueError(f"映射第 {i} 行需有唯一的别名、=> 和标准值")
        if k in pairs:
            raise ValueError(f"映射第 {i} 行的别名重复；每个别名只允许一个标准值")
        pairs[k]=v
    if len(pairs)>100:
        raise ValueError("最多配置 100 个别名")
    return pairs


def clean_rows(records, source, dest, trim, mapping, fill, limit):
    rows, trace = [], []
    group=Counter()
    stats=dict(totalRows=0, changedRows=0, trimHits=0, aliasHits=0, fillHits=0)
    for pos,r in records:
        raw=r[source]
        clean=raw
        tags=[]
        if trim and isinstance(clean,str):
            changed=clean.strip()
            if changed!=clean:
                tags.append("首尾去空白")
                stats["trimHits"]+=1
                clean=changed
        if isinstance(clean,str) and clean in mapping and mapping[clean]!=clean:
            clean=mapping[clean]
            tags.append("统一别名")
            stats["aliasHits"]+=1
        if clean is None and fill is not None:
            clean=fill
            tags.append("替代缺失")
            stats["fillHits"]+=1
        stats["totalRows"]+=1
        result=dict(original=scalar(raw),sourceRow=pos,changed=clean!=raw)
        result[dest]=scalar(clean)
        if len(rows)<limit:
            rows.append(result)
        if clean!=raw:
            stats["changedRows"]+=1
            if len(trace)<100:
                trace.append(dict(result,rule="、".join(tags)))
        group[clean]+=1  # None, "", text "0", and numeric 0 are distinct keys.
    grouped=[{dest:scalar(k),"count":n} for k,n in sorted(group.items(),key=lambda item:(item[0] is None,str(item[0])))[:2000]]
    truncated=(["rows"] if stats["totalRows"]>len(rows) else [])+(["auditRows"] if stats["changedRows"]>len(trace) else [])+(
        ["groupRows"] if len(group)>len(grouped) else [])
    return dict(rows=rows,groupRows=grouped,auditRows=trace,truncatedRowSets=truncated,**stats)


def configuration(p):
    source=p.get("clean_source","primary")
    if source not in {"primary","auxiliary"}:
        raise ValueError("请选择主数据或辅助字典")
    field=p.get("clean_input")
    if not isinstance(field,str) or not field:
        raise ValueError("请选择原始列")
    enabled=p.get("clean_active",True)
    if type(enabled) is not bool:
        raise ValueError("派生列应为启用或关闭")
    out=output_key(p.get("clean_column"))
    if field==out:
        raise ValueError("清洗新列名不能覆盖原列")
    trim=p.get("clean_trim",True)
    if type(trim) is not bool:
        raise ValueError("去空白应为启用或关闭")
    mapping=aliases(p.get("clean_aliases"))
    fill=p.get("clean_fill")
    if fill is not None and (not isinstance(fill,str) or len(fill)>160 or not fill.strip()):
        raise ValueError("缺失替代值应是最多 160 字的非空文本；不填则保留原缺失")
    limit=p.get("clean_limit",200)
    if type(limit) is not int or not 1<=limit<=1000:
        raise ValueError("清洗明细展示量只能在 1 至 1000 行间选择，汇总按全部记录")
    return source,field,out,trim,mapping,fill,limit,enabled


class SourceCleaning:
    module="source_cleaning"
    DIRECT_LOCAL_ACCESS=True
    PARAM_SCHEMA={
        "clean_source":docs("enum","配置使用的来源",default="primary",options=["primary","auxiliary"]),
        "clean_input":docs("string","要对照的原始字段",True),
        "clean_column":docs("string","新增清洗列名（原列不改）",True),
        "clean_active":docs("boolean","生成清洗列（关闭后只保留原列）",default=True),
        "clean_trim":docs("boolean","首尾去空白",default=True),
        "clean_aliases":docs("string","别名到标准值（每行填写 别名 => 标准值）"),
        "clean_fill":docs("string","替代真正缺失的值（可选）"),
        "clean_limit":docs("integer","展示的明细行数上限",default=200),
    }
    PARAM_KEYS=tuple(PARAM_SCHEMA)

    def build_query(self,definition,context):
        return None

    def normalize(self,definition,response,context):
        source,field,out,trim,mapping,fill,limit,enabled=configuration(definition.params)
        right=source=="auxiliary"
        snap=context.get("aux_snapshot" if right else "snapshot")
        label="辅助字典" if right else "主表"
        if not snap:
            return dict(status="missing_source",scopeSeries=True,scope=f"{label}没有可用版本",rows=[])
        q=None if right else primary_query(context)
        if field not in snap.schema or q and field not in q.types:
            raise ValueError("当前有效版本没有可读的原列")
        if out in snap.schema:
            raise ValueError("清洗新列名不能覆盖来源已有字段")
        if mapping and snap.schema[field] not in {"keyword","string","text"}:
            raise ValueError("别名映射仅用于文本字段；数字 0 不会被当成文本“0”")
        records=snapshot_rows(snap,[field],q)
        if not enabled:
            summary=clean_rows(records,field,"original",False,{},None,limit)
            return dict(summary,status="ok",scopeSeries=True,cleanColumn=None,
                        scope=f"{label} v{snap.version} · 已关闭派生列，当前仍为原始值。",
                        labels=dict(original="原始值（未清洗）",sourceRow="源行序号",changed="是否变化",count="行数"))
        summary=clean_rows(records,field,out,trim,mapping,fill,limit)
        scope=(f"{label} v{snap.version} · 原列「{field}」保留，新分析列「{out}」。"
               f"检查 {summary['totalRows']} 行，变化 {summary['changedRows']} 行；"
               f"去空白 {summary['trimHits']}、别名映射 {summary['aliasHits']}、缺失替代 {summary['fillHits']}。"
               "只替代真正缺失值，不把空白串、文本 0 或数字 0 当成缺失。")
        labels=dict(original="原始值（逐行对照）",sourceRow="源行序号",changed="是否变化",
                    count="行数",rule="命中规则",**{out:out})
        return dict(summary,status="ok",scopeSeries=True,scope=scope,labels=labels,cleanColumn=out)
