"""Column diagnostics with explicit separation of original text and typed snapshots."""
from __future__ import annotations

import json
from decimal import Decimal, InvalidOperation

from terminator.analysis.metrics.standalone import score_topics
from terminator.analysis.metrics.standalone.contributions import docs
from terminator.analysis.portable.definition import TEXT
from terminator.data.link_sources import primary_query, snapshot_rows

_MAX_SAMPLE = 100
_LABELS = dict(field="检查字段", total="检查行数", blank="未填", format_error="格式错", out_of_range="超界或不在可选值",
               unknown="原始证据不足", valid="有效", row="源行序号（有效记录）", reason="问题", missing_column="字段缺失")


def _number(raw):
    if type(raw) not in (str, int, float, Decimal) or len(str(raw))>80:
        return None
    try:
        n=Decimal(str(raw).strip())
        return n if n.is_finite() else None
    except InvalidOperation:
        return None


def parse_rules(raw):
    if isinstance(raw,str):
        if len(raw)>48_000:
            raise ValueError("规则内容过长")
        try:
            raw=json.loads(raw)
        except (json.JSONDecodeError, RecursionError) as exc:
            raise ValueError("字段规则不是合法的 JSON") from exc
    if not isinstance(raw, dict) or not 1<=len(raw)<=16:
        raise ValueError("请为 1–16 列分别设规则，如 {\"评分\":{\"type\":\"integer\",\"min\":0,\"max\":100}}")
    rules={}
    for col,cfg in raw.items():
        if not isinstance(col,str) or not col.strip() or len(col)>160 or not isinstance(cfg,dict):
            raise ValueError("规则应使用列名对应的设置对象")
        if cfg.keys()-{"type","min","max","values"}:
            raise ValueError(f"字段「{col}」仅接受 type、min、max、values")
        kind=cfg.get("type","text")
        if kind not in {"text","integer","number"}:
            raise ValueError(f"字段「{col}」的 type 应是 text、integer 或 number")
        raw_values=cfg.get("values")
        if raw_values is not None and (not isinstance(raw_values,list) or not raw_values or len(raw_values)>100 or
                                       any(type(v) not in (str,int,float) for v in raw_values)):
            raise ValueError(f"字段「{col}」的 values 必须是一组非空可选值，最多 100 项")
        if kind=="text":
            if "min" in cfg or "max" in cfg or any(type(v) is not str for v in (raw_values or [])):
                raise ValueError(f"文本字段「{col}」仅接受文本 values，不使用数值范围")
            rules[col]=(kind,None,None,set(raw_values) if raw_values is not None else None)
            continue
        lb,ub=(_number(cfg.get(k)) for k in ("min","max"))
        values=[_number(x) for x in raw_values] if raw_values is not None else None
        if ("min" in cfg and lb is None) or ("max" in cfg and ub is None) or (lb is not None and ub is not None and lb>ub):
            raise ValueError(f"字段「{col}」的数值上下界无效")
        if values is not None and any(v is None or kind=="integer" and v!=v.to_integral_value() for v in values):
            raise ValueError(f"字段「{col}」的可选值不符合指定数值类型")
        rules[col]=(kind,lb,ub,set(values) if values is not None else None)
    return rules


def check_value(raw, rule, raw_text):
    kind, lower, upper, choices=rule
    if raw is None:
        return "blank" if raw_text else "unknown"
    if isinstance(raw,str) and not raw.strip():
        return "blank"
    if kind=="text":
        if not isinstance(raw,str):
            return "format_error"
        value=raw
    else:
        value=_number(raw)
        if value is None or kind=="integer" and (value!=value.to_integral_value() or
                isinstance(raw,str) and not raw.strip().lstrip("+-").isdigit()):
            return "format_error"
    if lower is not None and value<lower or upper is not None and value>upper or choices is not None and value not in choices:
        return "out_of_range"
    return "valid"


def quality(records, rules, fields, origin, version):
    rows={}
    missing=[]
    for col in rules:
        if col in fields:
            rows[col]=dict(field=col,total=0,blank=0,format_error=0,out_of_range=0,unknown=0,valid=0)
        else:
            missing.append(col)
    audits=[]
    affected=unknown_rows=total=events=0
    for pos,row in records:
        total+=1
        proven=unknown=False
        for col,out in rows.items():
            result=check_value(row[col],rules[col],fields[col] in TEXT)
            out["total"]+=1
            out[result]+=1
            if result!="valid":
                unknown|=result=="unknown"
                proven|=result!="unknown"
                events+=1
                if len(audits)<_MAX_SAMPLE:
                    audits.append(dict(field=col,row=pos,reason=_LABELS[result]))
        affected+=proven
        unknown_rows+=unknown
    scope=f"{origin} v{version} · {total} 行中 {affected} 行有已确认问题（跨字段不重复计行）。"
    if missing:
        scope+=" 整列缺失："+"、".join(missing)+"；未把这些列计作每行都未填。"
    if unknown_rows:
        scope+=f" {unknown_rows} 行有已转换的空值，当前证据不足以区分未填与解析失败。"
    scope+=" 明细只展示少量行序号，不回显单元格原值。"
    for col,out in rows.items():
        scope+=f" {col}：未填 {out['blank']}、格式错 {out['format_error']}、超界 {out['out_of_range']}、有效 {out['valid']}。"
    return dict(scopeSeries=True, labels=_LABELS, status="ok", scope=scope, rows=list(rows.values()),
                auditRows=audits, total=total, affectedRows=affected, uncertainRows=unknown_rows, missingColumns=missing,
                truncatedRowSets=["auditRows"] if events>len(audits) else [])


class ColumnQuality:
    module="column_quality"
    DIRECT_LOCAL_ACCESS=True
    PARAM_SCHEMA={
        "quality_source":docs("enum","要检查的数据来源",default="primary",options=["primary","auxiliary"]),
        "quality_rules":docs("string","按列设置格式、允许范围或可选值",True),
        **score_topics.PARAMS,
    }
    PARAM_KEYS=tuple(PARAM_SCHEMA)

    def build_query(self, definition, context):
        return None

    def normalize(self, definition, response, context):
        p=definition.params
        if score_topics.enabled(p):
            if definition.inputs:
                raise ValueError("低评分主题直接核对当前主表，不绑定其他上游")
            return score_topics.analyze(score_topics.configuration(p, parse_rules(p.get("quality_rules"))), context)
        source=p.get("quality_source","primary")
        if source not in {"primary","auxiliary"}:
            raise ValueError("请选择主数据或辅助字典")
        auxiliary=source=="auxiliary"
        origin="当前辅助字典原始文本" if auxiliary else "当前主表可见存量"
        snap=context.get("aux_snapshot" if auxiliary else "snapshot")
        if snap is None:
            return dict(scopeSeries=True,status="missing_source",scope=f"{origin}没有可检查版本",rows=[])
        rules=parse_rules(p.get("quality_rules"))
        query=None if auxiliary else primary_query(context)
        fields={k:v for k,v in snap.schema.items() if query is None or k in query.types}
        cols=[k for k in rules if k in fields]
        return quality(snapshot_rows(snap, cols, query),rules,fields,origin,snap.version)
