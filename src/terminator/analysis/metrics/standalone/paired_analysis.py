"""Exact portable queries for paired values and monthly matched targets."""
from __future__ import annotations

from collections import defaultdict
from decimal import Decimal, localcontext
import re

from terminator.analysis.portable import AnalysisSpec, Dimension, Measure
from terminator.analysis.metrics.standalone.contributions import D0, decimal, docs, exact, numeric, ratio, source_rows


def count(x):
    return x if type(x) is int and x>=0 else None


class RankCorrelation:
    module = "rank_correlation"
    PARAM_SCHEMA = {
        "x_field": docs("string", "逐行配对的第一数值列", True),
        "y_field": docs("string", "逐行配对的第二数值列", True),
        "group_field": docs("string", "选填，按组重新排序和计算"),
    }
    PARAM_KEYS = tuple(PARAM_SCHEMA)

    def build_analysis(self, definition):
        if definition.inputs:
            raise ValueError("秩相关需要对当前数据的同一行配对，不能接分列汇总")
        x,y=exact(definition.params,("x_field","y_field"))
        dims=[Dimension(key="x",field=x),Dimension(key="y",field=y)]
        group=definition.params.get("group_field")
        if group:
            dims.append(Dimension(key="group",field=group))
        return AnalysisSpec(dimensions=dims,measures=[
            Measure(key="count",op="count"),
            Measure(key="check_x",op="min",field=x),Measure(key="check_y",op="min",field=y)
        ])

    def build_query(self, definition, context):
        return None

    def normalize(self, definition, response, context):
        p=definition.params
        return rank_result(response,p["x_field"]+" × "+p["y_field"],bool(p.get("group_field")))


def _rank_stats(rows,key,pair):
    counts_x=defaultdict(int);counts_y=defaultdict(int);weights=defaultdict(int)
    total=0
    for row in rows:
        n=count(row.get("count"))
        if n is None:
            raise ValueError("秩相关来源缺少有效的配对权重")
        total+=n
        x,y=decimal(row.get("x")),decimal(row.get("y"))
        if x is None or y is None or not n:
            continue
        weights[x,y]+=n
        counts_x[x]+=n
        counts_y[y]+=n
    n=sum(weights.values())
    out=dict(group=key,pair=pair,method="spearman",total=total,valid=n,excluded=total-n,
             tied_x=n-len(counts_x),tied_y=n-len(counts_y),r=None,status="ok",reason=None)
    if n<3:
        return dict(out,status="insufficient",reason=f"只有 {n} 个有效配对，少于 3 对不可算")
    if len(counts_x)<2 or len(counts_y)<2:
        return dict(out,status="constant",reason="至少一列在有效样本内为常量，秩相关不可算")
    # Store twice the centred average rank, an exact integer for sorted tie runs.
    def ranks(counts):
        rank={}
        preceding=0
        for v,f in sorted(counts.items()):
            rank[v]=2*preceding+f-n
            preceding+=f
        return rank
    rx,ry=ranks(counts_x),ranks(counts_y)
    xx=sum(rx[x]**2*k for x,k in counts_x.items())
    yy=sum(ry[y]**2*k for y,k in counts_y.items())
    xy=sum(rx[x]*ry[y]*k for (x,y),k in weights.items())
    with localcontext() as ctx:
        ctx.prec=48
        r=Decimal(xy)/(Decimal(xx)*yy).sqrt()
    return dict(out,r=float(max(Decimal(-1),min(Decimal(1),r))))


def rank_result(data,pair,grouped=False):
    rows,incomplete=source_rows(data,"items")
    if incomplete:
        return dict(rows=[],method="spearman",status="incomplete",reason="配对结果被截断或近似，不能按可见结果重排秩")
    all_stats=_rank_stats(rows,"全部",pair)
    groups=defaultdict(list)
    if grouped:
        for row in rows:
            key=row.get("group")
            groups[(type(key),key)].append(row)
    section=[_rank_stats(keyrows,k[1],pair) for k,keyrows in sorted(groups.items(),key=lambda p:(str(p[0][1]),str(p[0][0])))]
    return dict(all_stats,rows=[all_stats,*section],grouped=grouped)


class MonthlyTargetComparison:
    module = "monthly_target_comparison"
    EXACT_RESULT_VALUES = True
    PARAM_SCHEMA = {
        "group_field": docs("string", "门店或业务对象", True),
        "month_date_field": docs("string", "决定归属月份的业务日期", True),
        "actual_field": docs("string", "可加的逐笔实际值", True),
        "target_field": docs("string", "每店每月最多一条目标；其他明细行留空", True),
    }
    PARAM_KEYS = tuple(PARAM_SCHEMA)

    def build_analysis(self, definition):
        if definition.inputs:
            raise ValueError("月度目标需要在同一数据集中配对业务键与目标")
        g,t,a,p=exact(definition.params,("group_field","month_date_field","actual_field","target_field"))
        return AnalysisSpec(dimensions=[Dimension(key="group",field=g),Dimension(key="month",field=t,grain="month")],measures=[
            Measure(key="rows_count",op="count"),
            Measure(key="actual",op="sum",field=a,precision=8),
            Measure(key="target",op="max",field=p,precision=8),
            Measure(key="target_count",op="present",field=p)
        ])

    def build_query(self, definition, context):
        return None

    def normalize(self, definition, response, context):
        with localcontext() as ctx:
            ctx.prec=60
            return monthly_targets(response)


def monthly_targets(data):
    rows,incomplete=source_rows(data,"items")
    if incomplete:
        return dict(rows=[],status="incomplete",reason="月度来源被截断或近似，不能拼接累计目标")
    groups=defaultdict(dict)
    uncovered=0
    for row in rows:
        key,m=row.get("group"),row.get("month")
        if key is None or key=="" or not isinstance(m,str) or not re.fullmatch(r"[0-9]{4}-(0[1-9]|1[0-2])(?:-01)?",m):
            uncovered+=count(row.get("rows_count")) or 0
            continue
        by=groups[(type(key),key)]
        if m[:7] in by:
            raise ValueError("通用月度来源出现重复配对键")
        by[m[:7]]=row
    out=[]
    for (_,key),months in sorted(groups.items(),key=lambda p:(str(p[0][1]),str(p[0][0]))):
        total_a=matched_a=matched_t=monthly_gaps=D0
        paired=observed=0
        for m,row in sorted(months.items()):
            n=count(row.get("target_count"))
            if n is None:
                raise ValueError("月度来源缺少目标行数")
            a,t=decimal(row.get("actual")),decimal(row.get("target"))
            status="duplicate_target" if n>1 else "missing_target" if n==0 else "invalid_target" if t is None or t<0 else "missing_actual" if a is None else "zero_target" if t==0 else "ok"
            if n!=1 or t is None or t<0:
                t=None
            observed+=1
            if a is not None:
                total_a+=a
            gap=None
            if a is not None and t is not None:
                paired+=1
                matched_a+=a
                matched_t+=t
                gap=max(D0,t-a)
                monthly_gaps+=gap
            reason={
               "duplicate_target":f"{m} 的目标出现 {n} 条，不使用任何一条",
               "missing_target":"本月未提供目标", "missing_actual":"已找到目标，本月没有实际记录",
               "invalid_target":"目标不是有效的非负数", "zero_target":"目标为零，本期达成率不可算",
            }.get(status)
            out.append(dict(group=key,month=m,actual=numeric(a),target=numeric(t),target_count=n,
                delta=numeric(a-t) if a is not None and t is not None else None,
                attainment_pct=ratio(a,t) if a is not None and t is not None else None,
                gap=numeric(gap),status=status,reason=reason,
                cumulative_actual_all=numeric(total_a),cumulative_actual_matched=numeric(matched_a),
                cumulative_target=numeric(matched_t),cumulative_pct=ratio(matched_a,matched_t),
                cumulative_net_gap=numeric(max(D0,matched_t-matched_a)) if paired else None,
                cumulative_monthly_gap=numeric(monthly_gaps) if paired else None,
                cumulative_observed_months=observed,cumulative_paired_months=paired,
                cumulative_incomplete=paired<observed))
    return dict(rows=out,status="ok" if out else "empty",excluded_key_rows=uncovered,
                reason="未统计门店键或月份为空的明细" if uncovered else None,
                scope="累计比例使用实际与唯一目标均可用的月份；已列出覆盖数，未出现的月份不会补零")
