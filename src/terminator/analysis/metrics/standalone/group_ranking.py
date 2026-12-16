"""Ranking partitions over exact portable aggregates and aligning saved boards by object key."""
from __future__ import annotations

from collections import defaultdict
from datetime import date, timedelta

from terminator.analysis.portable import AnalysisSpec, Dimension, Measure, Period
from terminator.analysis.metrics.standalone.contributions import decimal, docs, numeric


def enum(desc, default, *options):
    return docs("enum", desc, default=default, options=list(options))


def limit(params, name="rank_limit"):
    value = params.get(name)
    if value is not None and (type(value) is not int or not 1 <= value <= 10_000):
        raise ValueError("展示上限必须是 1 至 10000 的整数")
    return value


def metric_date(text, label):
    if not text:
        return None
    try:
        day = date.fromisoformat(text)
        if day.isoformat() != text or day.year >= 9999:
            raise ValueError
        return day
    except (ValueError, TypeError) as exc:
        raise ValueError(f"{label}请填写 YYYY-MM-DD") from exc


class WithinGroupRank:
    module = "within_group_rank"
    EXACT_RESULT_VALUES = True
    PARAM_SCHEMA = {
        "rank_object_field": docs("string","对象的稳定业务键，不能使用可能同名的显示名",True,fieldType="not_datetime"),
        "rank_group_field": docs("string","可选的分组键，各组分别排名",fieldType="not_datetime"),
        "rank_measure": enum("排名使用记录数、数值合计或均值","sum","sum","count","avg"),
        "rank_value_field": docs("string","排名的数值字段（记录数不需要）",fieldType="numeric"),
        "rank_direction": enum("排序方向","rank_desc","rank_desc","rank_asc"),
        "rank_ties": enum("并列时的名次规则","competition","competition","dense","ordinal"),
        "rank_boundary": enum("前 N 的边界","by_rank","by_rank","by_rows"),
        "rank_limit": docs("integer","每组仅展示前 N；不截断计算和下游比较"),
        "rank_time_field": docs("string","选择时间字段后可限定排名的数据区间",fieldType="datetime"),
        "rank_start": docs("string","排名区间起日（含，YYYY-MM-DD）"),
        "rank_end": docs("string","排名区间止日（含，YYYY-MM-DD）"),
    }
    PARAM_KEYS = tuple(PARAM_SCHEMA)

    def build_analysis(self, definition):
        p = definition.params
        if definition.inputs:
            raise ValueError("组内排名直接读取当前方案数据")
        key, group = p.get("rank_object_field"), p.get("rank_group_field")
        if not key or key == group:
            raise ValueError("请选择稳定对象键，不能和分组字段相同")
        method, field = p.get("rank_measure","sum"), p.get("rank_value_field")
        if method not in {"sum","count","avg"} or method != "count" and not field:
            raise ValueError("请选择排名度量及数值字段")
        lo, hi = metric_date(p.get("rank_start"),"起日"), metric_date(p.get("rank_end"),"止日")
        when = p.get("rank_time_field")
        if (lo or hi) and not when or lo and hi and lo > hi:
            raise ValueError("日期区间须指定日期字段，止日不能早于起日")
        period = Period(field=when,start=lo.isoformat() if lo else None,
                        end=(hi+timedelta(days=1)).isoformat() if hi else None) if lo or hi else None
        dims = [Dimension(key="key",field=key)]
        if group:
            dims.append(Dimension(key="group",field=group))
        rank_rules(p)
        return AnalysisSpec(dimensions=dims,measures=[Measure(key="value",op=method,field=None if method=="count" else field)],period=period)

    def build_query(self, definition, context):
        return None

    def normalize(self, definition, response, context):
        return ranking(definition.params,response)


def rank_rules(p):
    rules = (p.get("rank_direction","rank_desc"),p.get("rank_ties","competition"),p.get("rank_boundary","by_rank"))
    if rules[0] not in {"rank_desc","rank_asc"} or rules[1] not in {"competition","dense","ordinal"} or rules[2] not in {"by_rank","by_rows"}:
        raise ValueError("请检查排序方向、并列方式及边界")
    return *rules, limit(p)


def ordering(key):
    if key is None:
        return 3, ""
    if type(key) is bool:
        return 0,int(key)
    if type(key) in (int,float):
        return 1,decimal(key)
    return 2,str(key)


def row_identity(row):
    return ordering(row["group"]),ordering(row["key"])


LABELS_RANK = dict(group="分组",key="对象键",rank="名次",value="统计值")
LABELS_CHANGE = dict(group="分组",key="对象键",current_rank="本期名次",previous_rank="上期名次",
                     rank_change="升降（上期减本期）",movement="变化",current_value="本期值",previous_value="上期值")


def ranking(p, data):
    direction, mode, boundary, top = rank_rules(p)
    labels = LABELS_RANK
    if data.get("complete") is not True or data.get("approximate") is not False:
        return dict(rows=[],ranking=[],rankSeries=True,labels=labels,status="incomplete",scope="来源被截断或近似，不按片段排名")
    partitions = defaultdict(list)
    ignored_blank = ignored_measure = 0
    group_field = p.get("rank_group_field")
    for fact in data.get("items",[]):
        group, key = fact.get("group") if group_field else "全部", fact.get("key")
        value = decimal(fact.get("value"))
        if key is None or key == "":
            ignored_blank += 1
            continue
        if value is None:
            ignored_measure += 1
            continue
        partitions[ordering(group)].append((group,key,value))
    ranks, visible = [], []
    for _,facts in sorted(partitions.items()):
        facts.sort(key=lambda item:(item[2].copy_negate() if direction=="rank_desc" else item[2],ordering(item[1])))
        dense, shared, last = 0, 0, None
        for i,(group,key,value) in enumerate(facts,1):
            if value != last:
                dense,shared,last = dense+1,i,value
            rank = {"competition":shared,"dense":dense,"ordinal":i}[mode]
            row = dict(group=group,key=key,rank=rank,value=numeric(value))
            ranks.append(row)
            if top is None or (rank if boundary=="by_rank" else i)<=top:
                visible.append(row)
    scope = f"组内{'降序' if direction=='rank_desc' else '升序'} · " + {
        "competition":"并列跳号","dense":"并列不跳号","ordinal":"唯一序号"}[mode]
    if top:
        scope += f" · 每组显示前 {top}" + (" 名（含边界并列）" if boundary=="by_rank" else " 行（同分按对象键）")
    scope += f" · 完整榜 {len(ranks)} 项，显示 {len(visible)} 项"
    if ignored_blank or ignored_measure:
        scope += f" · 无对象键 {ignored_blank} 项，无有效度量 {ignored_measure} 项不参排"
    signature = dict(direction=direction,ties=mode,group=group_field,key=p.get("rank_object_field"),
                     measure=p.get("rank_measure","sum"),valueField=p.get("rank_value_field") if p.get("rank_measure")!="count" else None,
                     timeField=p.get("rank_time_field"))
    return dict(rows=visible,ranking=ranks,rankSeries=True,labels=labels,status="ok",scope=scope,rankSpec=signature,
                ranked=len(ranks),listed=len(visible),rankDates=[p.get("rank_start"),p.get("rank_end")])


def check_ranking_links(item, definitions):
    inputs = item.get("inputs") or {}
    if set(inputs) != {"current","previous"} or inputs.get("current")==inputs.get("previous"):
        raise ValueError("名次变化需要分别绑定两份不同的组内排名指标")
    for key in ("current","previous"):
        if definitions.get(inputs[key],{}).get("module") != "within_group_rank":
            raise ValueError("名次变化只能绑定稳定对象键的组内排名指标")


class RankMovement:
    module = "rank_movement"
    PARAM_SCHEMA = {
        "current_board_only": docs("boolean","仅列本期在榜对象（关闭时还会列出离榜）",default=False),
        "movement_limit": docs("integer","变化表仅显示前 N 行，不改变进出榜判断"),
    }
    PARAM_KEYS = tuple(PARAM_SCHEMA)

    def build_query(self, definition, context):
        return None

    def normalize(self, definition, response, context):
        inputs = context.get("metric_inputs") or {}
        p = definition.params
        n = limit(p,"movement_limit")
        cur,old = (inputs.get(k,{}) for k in ("current","previous"))
        base = dict(rankSeries=True,labels=LABELS_CHANGE)
        if any(not r.get("rankSpec") or r.get("status")!="ok" for r in (cur,old)):
            return dict(base,rows=[],status="incomplete",scope="上期或本期没有完整榜单，不能认定入榜和离榜")
        if cur["rankSpec"] != old["rankSpec"]:
            return dict(base,rows=[],status="incompatible",scope="两期的分组、对象键、度量、日期字段、排序方向或并列方式不同，不能直接比较")
        q1,q0 = ({row_identity(e):e for e in r["ranking"]} for r in (cur,old))
        ids = sorted(set(q1)|set(q0),key=lambda k:(k[0],q1[k]["rank"] if k in q1 else float("inf"),k[1]))
        rows=[]
        for k in ids:
            now,before = q1.get(k),q0.get(k)
            if not now and p.get("current_board_only"):
                continue
            canonical = now or before
            a,b = now["rank"] if now else None,before["rank"] if before else None
            change = b-a if a is not None and b is not None else None
            rows.append(dict(group=canonical["group"],key=canonical["key"],current_rank=a,previous_rank=b,
                        rank_change=change,movement="新入榜" if not before else "离榜" if not now else
                        "上升" if change>0 else "下降" if change<0 else "持平",
                        current_value=now["value"] if now else None,previous_value=before["value"] if before else None))
        size = len(rows)
        window = lambda r: " 至 ".join(str(d or "未单独限定") for d in r.get("rankDates",[None,None]))
        scope = f"本期 {window(cur)}；上期 {window(old)}。按完整榜单对照，不用显示上限判断进出榜。"
        scope += {"competition":"并列跳号","dense":"并列不跳号","ordinal":"唯一序号"}[cur["rankSpec"]["ties"]]
        scope += f" · 本期 {len(q1)}、上期 {len(q0)}，这张表显示 {min(n,size) if n else size}/{size} 项"
        return dict(base,rows=rows[:n],status="ok",scope=scope,total=size)
