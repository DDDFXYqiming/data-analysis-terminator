"""Read-only indicators sharing exact source snapshots and one reconciliation pass."""
from __future__ import annotations

import re
from decimal import localcontext
from pathlib import Path

from terminator.analysis.metrics.standalone import linked_population
from terminator.analysis.metrics.standalone.contributions import docs
from terminator.analysis.portable.definition import NUMERIC
from terminator.data.link_sources import (
    check_columns, key_audit, keys, primary_query, snapshot_rows, source_reconcile, type_family,
)

LABELS={
    "source":"可信来源","version":"数据版本","completeRows":"完整键行数","missingRows":"缺失键行数",
    "duplicateGroups":"重复键组数","duplicateRows":"重复涉及行数","uniqueKeys":"完整唯一键数","status":"检查结论",
    "category":"核对类型","key":"业务键","affected":"影响行数","positions":"源行序号（样例）",
    "group":"按补充字段分组","rows":"行数","amount":"金额","__lookup_status":"关联结果",
}


class SourceKeyAudit:
    module="source_key_audit"
    DIRECT_LOCAL_ACCESS=True
    PARAM_SCHEMA={
        "audit_source":docs("enum","检查已保存的哪个来源",default="primary",options=["primary","auxiliary"]),
        "audit_keys":docs("array","候选键列，按填写顺序组成联合键",True,itemType="string"),
    }
    PARAM_KEYS=tuple(PARAM_SCHEMA)

    def build_query(self,definition,context):
        return None

    def normalize(self,definition,response,context):
        p=definition.params
        cols=keys(p.get("audit_keys"))
        target=p.get("audit_source","primary")
        if target not in {"primary","auxiliary"}:
            raise ValueError("请在当前主表和辅助字典之间选择来源")
        aux=target=="auxiliary"
        snap=context.get("aux_snapshot" if aux else "snapshot")
        name="当前辅助字典存量" if aux else "当前主表存量"
        if snap is None:
            return dict(status="missing_source",scopeSeries=True,linkSeries=True,scope=name+"尚无有效版本",rows=[],auditRows=[])
        summary,details,note=key_audit(snapshot_rows(snap,cols,None if aux else primary_query(context)),cols,name,snap.version)
        return dict(scopeSeries=True,linkSeries=True,labels=LABELS,status="ok",scope=note,rows=[summary],auditRows=details,
                    completeRows=summary["completeRows"],missingRows=summary["missingRows"],duplicateGroups=summary["duplicateGroups"],
                    duplicateRows=summary["duplicateRows"],uniqueKeys=summary["uniqueKeys"],
                    truncatedRowSets=["auditRows"] if summary["duplicateGroups"]+summary["missingRows"]>len(details) else [])


def settings(p, primary, auxiliary):
    left=keys(p.get("lookup_left_keys"))
    right=keys(p.get("lookup_right_keys"))
    out=keys(p.get("lookup_columns"),maximum=24)
    if len(left)!=len(right):
        raise ValueError("左键与右键列数不同，联合键须按相同顺序配对")
    check_columns(primary,left)
    check_columns(auxiliary,[*right,*out])
    if any(type_family(primary.schema[a])!=type_family(auxiliary.schema[b]) for a,b in zip(left,right,strict=True)):
        raise ValueError("关联键两边类型不兼容；编号应统一为保留前导零的文本，或另选匹配列")
    mode=p.get("lookup_mode","left")
    if mode not in {"left","inner"}:
        raise ValueError("只能选择左关联或内关联")
    policy=p.get("lookup_collision","prefix")
    if policy not in {"prefix","reject_collision"}:
        raise ValueError("请选择右列前缀或重名时报错")
    prefix=str(p.get("lookup_prefix","字典_")).strip() if policy=="prefix" else ""
    if (policy=="prefix" and not prefix) or len(prefix)>30 or re.search(r"[.\[\]\r\n\t]",prefix):
        raise ValueError("右列前缀不能为空、超过 30 字或包含路径符号")
    final=[prefix+k for k in out]
    if "__lookup_status" in primary.schema or set(final)&(primary.schema.keys()|{"__lookup_status"}):
        raise ValueError("右列与主表或关联状态列重名。请调整前缀，主表字段不被覆盖")
    grouping=p.get("lookup_group_column") or None
    filter_name=p.get("lookup_filter_column") or None
    filter_value=p.get("lookup_filter_value")
    if (grouping and grouping not in out) or (filter_name and filter_name not in out):
        raise ValueError("分组和筛选只能选择已选中的补充字段")
    if bool(filter_name)!=bool(filter_value):
        raise ValueError("请同时提供筛选列和文本值")
    amount=p.get("lookup_amount_field") or None
    if amount and primary.schema.get(amount) not in NUMERIC:
        raise ValueError("金额字段必须是主表中的数值列")
    limit=p.get("lookup_limit",200)
    if type(limit) is not int or not 1<=limit<=1000:
        raise ValueError("关联明细展示范围为 1 至 1000 行；汇总仍按全部结果")
    return dict(left=left,right=right,columns=out,group=grouping,amount=amount,prefix=prefix,
                filter=filter_name,filterValue=filter_value,mode=mode,limit=limit)


class LookupReconcile:
    module="lookup_reconcile"
    DIRECT_LOCAL_ACCESS=True
    PARAM_SCHEMA={
        "lookup_left_keys":docs("array","主表联合键列（填入顺序就是配对顺序）",True,itemType="string"),
        "lookup_right_keys":docs("array","辅助字典联合键列",True,itemType="string"),
        "lookup_columns":docs("array","从辅助字典补充的列",True,itemType="string"),
        "lookup_mode":docs("enum","保留全部主表或只保留匹配行",default="left",options=["left","inner"]),
        "lookup_collision":docs("enum","补充列与主表字段重名时的策略",default="prefix",options=["prefix","reject_collision"]),
        "lookup_prefix":docs("string","补充字段前缀",default="字典_"),
        "lookup_group_column":docs("string","按选中的补充字段分组"),
        "lookup_filter_column":docs("string","按选中的补充字段精确筛选"),
        "lookup_filter_value":docs("string","补充字段的筛选值"),
        "lookup_amount_field":docs("string","可选主表数值列，用于汇总与核对金额",fieldType="numeric"),
        "lookup_limit":docs("integer","只限制展示明细行，匹配与金额使用全量",default=200),
        **linked_population.PARAMS,
    }
    PARAM_KEYS=tuple(PARAM_SCHEMA)

    def build_query(self,definition,context):
        return None

    def normalize(self,definition,response,context):
        data=dict(scopeSeries=True,linkSeries=True,labels=LABELS)
        primary,auxiliary=context.get("snapshot"),context.get("aux_snapshot")
        if linked_population.configured(definition.params):
            from terminator.data.dataset import DatasetVersionUnavailable
            from terminator.data.link_sources import auxiliary_at_version

            config = linked_population.configuration(definition.params)
            if definition.inputs:
                raise ValueError("人员分母只能使用当前主表和本方案辅助字典，不能绑定其他上游")
            missing = "missing_source"
            if config.pin is not None and primary:
                if not context.get("profile_path"):
                    raise ValueError("无法确认固定的辅助字典版本属于当前方案")
                try:
                    auxiliary = auxiliary_at_version(Path(context["profile_path"]), context["data_profile"], config.pin)
                except DatasetVersionUnavailable:
                    auxiliary, missing = None, "version_unavailable"
            return linked_population.normalize(config, primary, auxiliary, context, missing=missing)
        if not primary or not auxiliary:
            return dict(data,status="missing_source",scope="主表和辅助字典都需要有效版本才能关联",rows=[],auditRows=[],groupRows=[])
        p=settings(definition.params,primary,auxiliary)
        query=primary_query(context)
        selected=[name for name in primary.schema if name in query.types]
        if not set(p["left"]+[k for k in [p["amount"]] if k]) <= set(selected):
            raise ValueError("关联主表只允许使用当前方案仍声明的字段")
        original=snapshot_rows(primary,selected,query)
        dictionary=snapshot_rows(auxiliary,list(dict.fromkeys(p["right"]+p["columns"])))
        with localcontext() as dec:
            dec.prec=50
            result=source_reconcile(original,dictionary,p,primary.version,auxiliary.version)
        labels={**LABELS,**{p["prefix"]+k:p["prefix"]+k for k in p["columns"]}}
        return {**data,**result,"labels":labels}
