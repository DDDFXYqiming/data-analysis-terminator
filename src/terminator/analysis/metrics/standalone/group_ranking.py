"""Ranking partitions over exact portable aggregates and aligning saved boards by object key."""
from __future__ import annotations

from collections import Counter, defaultdict
from datetime import date, timedelta
import json
from math import isfinite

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


RESULT_INPUT = {
    "rank_result_rows": docs("string", "已保存上游的公开行集", formOmit="使用排名来源选择器"),
    "rank_result_object": docs("string", "公开行集中的对象键", formOmit="使用排名来源选择器"),
    "rank_result_groups": docs("array", "公开行集中的全部其余粒度键", itemType="string", formOmit="使用排名来源选择器"),
    "rank_result_value": docs("string", "公开行集中的排名数值列", formOmit="使用排名来源选择器"),
    "rank_result_period_key": docs("string", "可选：组内的 YYYY-MM 账期键", formOmit="使用排名来源选择器"),
    "rank_result_month": docs("string", "可选：仅取这一明确账期", formOmit="使用排名来源选择器"),
    "rank_result_adjacent": docs("boolean", "同一完整行集逐月与上一个自然月比较", formOmit="使用排名来源选择器"),
    "rank_result_growth_threshold": docs("number", "严格超过的环比百分比；省略不列达标月份", formOmit="使用排名来源选择器"),
}
RAW_INPUT = {"rank_object_field", "rank_group_field", "rank_measure", "rank_value_field",
             "rank_time_field", "rank_start", "rank_end"}


def result_binding(params):
    rows, obj, value = (params.get(key) for key in ("rank_result_rows", "rank_result_object", "rank_result_value"))
    groups = params.get("rank_result_groups", [])
    def named(key):
        return isinstance(key, str) and bool(key) and len(key) <= 160 and key == key.strip()
    if RAW_INPUT.intersection(params):
        raise ValueError("排名来源只能选已保存结果或当前方案数据，不能混用")
    if not isinstance(groups, list) or len(groups) > 31 or not all(named(k) for k in [rows, obj, value, *groups]):
        raise ValueError("请选择公开行集、对象键和数值列")
    grain = [obj, *groups]
    if len(set(grain)) != len(grain) or value in grain:
        raise ValueError("对象键、分组键和数值列不能重复")
    month_key, month = params.get("rank_result_period_key"), params.get("rank_result_month")
    adjacent = params.get("rank_result_adjacent", False)
    threshold = params.get("rank_result_growth_threshold")
    if type(adjacent) is not bool or threshold is not None and (
            not adjacent or type(threshold) not in (int, float) or decimal(threshold) is None):
        raise ValueError("环比阈值仅用于逐月比较，须为有限百分数")
    if adjacent:
        if month_key not in groups or month is not None:
            raise ValueError("逐月比较请选择原分组中的月份键，不另指定单月")
    elif month_key is not None or month is not None:
        if month_key not in groups or not isinstance(month, str) or len(month) != 7:
            raise ValueError("按账期排名请选择分组中的月份键和 YYYY-MM")
        metric_date(month+"-01", "排名账期")
    rank_rules(params)
    return rows, obj, groups, value


def check_result_rank_binding(item, definitions):
    from ..result_contract import composition_fields, describe

    inputs = item.get("inputs") or {}
    if not inputs and not RESULT_INPUT.keys() & item.keys():
        return
    source = inputs.get("source")
    if set(inputs) != {"source"} or source == item.get("id") or source not in definitions:
        raise ValueError("请选择一个已保存的上游指标，不能引用自己")
    rows, obj, groups, value = result_binding(item)
    definition = definitions[source]
    shape = describe(definition["module"], definition)
    fields = composition_fields(shape, rows)
    if not fields or value not in fields or fields[value]["type"] not in {"integer", "number"}:
        raise ValueError("排名列必须是上游公开的数值度量")
    grain = {k for k, c in shape["rowSets"][rows].items() if c.get("group")}
    if fields[value].get("group") or {*groups, obj} != grain or any(k not in fields for k in grain):
        raise ValueError("对象键和分组键须恰好保留上游全部粒度，不能裁键聚并")


def rank_saved_rows(params, source, source_id=None):
    from ..result_contract import composition_coverage

    rows, obj, groups, value = result_binding(params)
    def rejected(reason):
        return dict(rows=[], ranking=[], rankSeries=True, labels=LABELS_RANK, status="incomplete", scope=reason)
    if params.get("rank_result_adjacent") is True:
        return adjacent_months(params, source, source_id, rows, obj, groups, value)
    if composition_coverage(source, rows) != "complete" or not isinstance(source.get(rows), list):
        return rejected("上游没有可确认完整的公开行集，不按片段排名")
    period_key, period = params.get("rank_result_period_key"), params.get("rank_result_month")
    rank_groups = [key for key in groups if key != period_key]
    seen = set()
    items = []
    for line, row in enumerate(source[rows], 1):
        if not isinstance(row, dict) or not all(k in row for k in (obj, value, *groups)):
            return rejected(f"上游第 {line} 行缺少所选键或数值")
        group = tuple(row[k] for k in groups)
        key = row[obj]
        score = row[value]
        if any(type(x) not in (str, int, float, bool, type(None)) or type(x) is float and not isfinite(x)
               for x in (key, *group)) or (score is not None and
                (type(score) not in (float, int) or type(score) is float and not isfinite(score))):
            return rejected(f"上游第 {line} 行不符合公开标量列的类型")
        # Bind exact typed keys; text "001" is not an integer or a display label.
        ident = (ordering(key), ordering(group))
        if ident in seen:
            return rejected(f"上游第 {line} 行的完整业务键重复，不能排名")
        seen.add(ident)
        if period_key is not None and row[period_key] != period:
            continue
        items.append(dict(group=tuple(row[k] for k in rank_groups) if rank_groups else None, key=key, value=score))
    if period_key is not None and not items:
        return rejected(f"上游未观察到 {period} 的行，不能把缺期当空榜")
    out = ranking({**params, "rank_group_field": bool(rank_groups)},
                  dict(items=items, complete=True, approximate=False))
    for row in out["ranking"]:
        raw_group = row["group"]
        if not rank_groups:
            continue
        if len(rank_groups) == 1:
            row["group"] = raw_group[0]
        else:
            row["group"] = " · ".join(f"{field}={json.dumps(v, ensure_ascii=False)}"
                                     for field, v in zip(rank_groups, raw_group, strict=True))
    out["rankSpec"].update(source=source_id, sourceRows=rows, valueField=value,
                           group=rank_groups, key=obj, timeField=period_key)
    if period_key is not None:
        out["rankDates"] = [period, period]
        out["scope"] = f"选定账期 {period}。 " + out["scope"]
    out["scope"] = f"复用已保存的完整结果；数值列 {value}，不再次取数。 " + out["scope"]
    return out


ADJACENT_LIMIT = 100_000


def adjacent_months(params, source, source_id, row_set, obj, groups, value):
    from decimal import localcontext
    from ..result_contract import composition_coverage

    month_key = params["rank_result_period_key"]
    grain = [key for key in groups if key != month_key]
    common = {"source": source_id, "source_rows": row_set, "month_field": month_key,
              "object_field": obj, "partition_fields": grain, "measure_field": value}

    def unavailable(reason):
        return {**common, "rows": [], "adjacent_month_rows": [], "growth_month_rows": [], "complete": False,
                "status": "incomplete", "rowset_coverage": {"adjacent_month_rows": "unavailable",
                                                            "growth_month_rows": "unavailable"}, "scope": reason}

    incoming = source.get(row_set)
    if (composition_coverage(source, row_set) != "complete"
            or not isinstance(incoming, list) or len(incoming) > ADJACENT_LIMIT):
        return unavailable("未取得完整的已授权月度行集或超过上限，不按展示子集比较")
    by_month = defaultdict(dict)
    groups_by_key = {}
    for record in incoming:
        if not isinstance(record, dict) or any(dim not in record for dim in (obj, *groups, value)):
            return unavailable("上游缺少公开键或度量列")
        period = record[month_key]
        try:
            if not isinstance(period, str) or len(period) != 7:
                raise ValueError()
            metric_date(period + "-01", "账期")
        except ValueError:
            return unavailable("上游账期不是规范 YYYY-MM，不猜测月份")
        keys = tuple(record[k] for k in (*grain, obj))
        if any(type(x) not in (str, int, bool, float) or x == "" or type(x) is float and not isfinite(x) for x in keys):
            return unavailable("缺少有效业务复合键，不能将空键和真实对象合并")
        score = record[value]
        amount = decimal(score) if type(score) in (int, float) else None
        if score is not None and amount is None:
            return unavailable("上游数值列发生类型变化")
        key = ordering(keys)
        if key in by_month[period]:
            return unavailable("同一账期业务复合键重复，不猜选参与比较的行")
        by_month[period][key] = amount
        groups_by_key[key] = {"key": keys[-1], **{f"group{i}": v for i, v in enumerate(keys[:-1], 1)}}
    result, growth, comparable = [], defaultdict(list), Counter()
    threshold = decimal(params.get("rank_result_growth_threshold"))
    with localcontext() as ctx:
        ctx.prec = 55
        for period, current in sorted(by_month.items()):
            y, m = map(int, period.split("-"))
            last = f"{y if m > 1 else y-1:04}-{m-1 if m>1 else 12:02}" if y > 1 or m > 1 else None
            prior = by_month.get(last, {})
            for key in sorted(current.keys() | prior.keys()):
                if len(result) >= ADJACENT_LIMIT:
                    return unavailable("完整邻期对数超过上限，不输出部分走势")
                after, before = current.get(key), prior.get(key)
                delta, pct = None, None
                if last not in by_month:
                    state = "缺上期"
                elif key not in prior or key not in current:
                    state = "仅本期" if key in current else "仅上期"
                elif before is None or after is None:
                    state = "缺度量"
                else:
                    delta = after - before
                    if before > 0:
                        pct = delta * 100 / before
                        state = "可比"
                    else:
                        state = "上期为零" if before == 0 else "上期基数为负"
                if pct is not None:
                    comparable[key] += 1
                    if threshold is not None and pct > threshold:
                        growth[key].append(period)
                result.append({**groups_by_key[key], "period": period, "previous_period": last,
                               "previous_value": numeric(before), "current_value": numeric(after),
                               "delta": numeric(delta), "change_pct": numeric(pct), "state": state})
    months = [{**group, "growth_months": "、".join(growth[key]) if comparable[key] else None,
               "growth_count": len(growth[key]) if comparable[key] else None, "comparable_months":comparable[key]}
              for key, group in sorted(groups_by_key.items())] if threshold is not None else []
    return {**common, "rows": result, "adjacent_month_rows": result, "growth_month_rows": months,
            "complete": True, "status": "ok" if result else "empty",
            "rowset_coverage": {"rows": "complete", "adjacent_month_rows": "complete",
                                "growth_month_rows": "complete" if threshold is not None else "unavailable"},
            "scope": "同一完整公开行集，按实际相邻自然月比较；缺期与零基数分开，不用展示榜截取。"}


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
        **RESULT_INPUT,
    }
    PARAM_KEYS = tuple(PARAM_SCHEMA)

    def build_analysis(self, definition):
        p = definition.params
        if definition.inputs:
            result_binding(p)
            return None
        if RESULT_INPUT.keys() & p.keys():
            raise ValueError("已保存结果排名缺少上游指标")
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
        if definition.inputs:
            return rank_saved_rows(definition.params, (context.get("metric_inputs") or {}).get("source") or {},
                                   definition.inputs["source"])
        return ranking(definition.params,response)


def rank_rules(p):
    rules = (p.get("rank_direction","rank_desc"),p.get("rank_ties","competition"),p.get("rank_boundary","by_rank"))
    if rules[0] not in {"rank_desc","rank_asc"} or rules[1] not in {"competition","dense","ordinal"} or rules[2] not in {"by_rank","by_rows"}:
        raise ValueError("请检查排序方向、并列方式及边界")
    return *rules, limit(p)


def ordering(key):
    if isinstance(key, tuple):
        return 4, tuple(map(ordering, key))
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
    cur, prev = (definitions.get(inputs[key], {}) for key in ("current","previous"))
    if any(board.get("module") != "within_group_rank" for board in (cur, prev)):
        raise ValueError("名次变化只能绑定稳定对象键的组内排名指标")
    if cur.get("inputs") or prev.get("inputs"):
        period = cur.get("rank_result_month")
        before = prev.get("rank_result_month")
        match = ("rank_result_rows","rank_result_object","rank_result_groups","rank_result_value","rank_result_period_key")
        if (cur.get("inputs") != prev.get("inputs") or not isinstance(period, str) or not isinstance(before, str)
                or period <= before or any(cur.get(k, []) != prev.get(k, []) for k in match)
                or rank_rules(cur)[:2] != rank_rules(prev)[:2]):
            raise ValueError("请选择同一完整上游、相同排名口径且本期晚于上期的两份账期榜单")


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
