"""Portable session attribution and short-cycle cohort metrics.

Inputs are grouped by the full event key, not by a time bucket. Duplicate rows
do not multiply entities, and time ties do not silently become ordered steps.
"""
from __future__ import annotations

from collections import defaultdict
from datetime import date,datetime,time,timedelta

from terminator.analysis.metrics.standalone.contributions import docs, exact, source_rows
from terminator.analysis.portable import AnalysisSpec, Dimension, Measure
from terminator.analysis.portable.definition import instant, offset_minutes

HOUR=timedelta(hours=1)
DAY=timedelta(days=1)
STEP_NAMES=("event_entity_field","event_time_field","event_action_field")
SCHEMA={
    "event_entity_field":docs("string","事件对象字段",True),
    "event_time_field":docs("string","事件发生时间字段（日期时间）",True),
    "event_action_field":docs("string","事件名称字段",True),
    "business_timezone":docs("string","业务时区 UTC 或固定偏移，例如 +08:00",True,default="UTC"),
    "observation_end":docs("string","观察截止；仅填日期时含该业务日全天"),
}


def query(p, channel=False):
    fields=STEP_NAMES+("entry_channel_field",) if channel else STEP_NAMES
    user,t,action,*out=exact(p,fields)
    dims=[Dimension(key="entity",field=user),Dimension(key="time",field=t,grain="instant"),Dimension(key="event",field=action)]
    if out:
        dims.append(Dimension(key="channel",field=out[0]))
    return AnalysisSpec(dimensions=dims,measures=[Measure(key="count",op="count")],
                        timezone=p.get("business_timezone") or "UTC")


def cap(p,k,default,minimum,maximum):
    x=p.get(k,default)
    if type(x) is not int or not minimum<=x<=maximum:
        raise ValueError(f"{k} 必须是 {minimum} 至 {maximum} 的整数")
    return x


def end_of_observation(value, zone):
    if not value:
        return None
    t=instant(value,zone)
    if len(value)==10:
        return t+DAY-timedelta(milliseconds=1)
    return t


def events_from(data,p):
    rows,partial=source_rows(data,"items")
    if partial:
        return None,{}
    zone=p.get("business_timezone") or data.get("timezone") or "UTC"
    offset=timedelta(minutes=offset_minutes(zone))
    cutoff=end_of_observation(p.get("observation_end"),zone)
    explicit=cutoff is not None
    bad_key=bad_time=bad_action=0
    events=defaultdict(list)
    latest=None
    for r in rows:
        n=r.get("count")
        if type(n) is not int or n<1:
            raise ValueError("事件分组结果缺少正整数频数")
        k,a=r.get("entity"),r.get("event")
        if k is None or k=="" or type(k) not in (str,int,float,bool):
            bad_key+=n
            continue
        try:
            t=instant(r.get("time"),zone)
        except ValueError:
            bad_time+=n
            continue
        if not isinstance(a,str) or not a.strip():
            bad_action+=n
            continue
        if cutoff is not None and t>cutoff:
            continue
        latest=max(latest,t) if latest else t
        events[(type(k),k)].append((t,a,r.get("channel")))
    for stream in events.values():
        stream.sort(key=lambda e:e[0])
    return events,dict(cutoff=cutoff or latest,observation_explicit=explicit,timezone=zone,offset=offset,
         missing_key=bad_key,bad_time=bad_time,bad_action=bad_action)


def notes(info):
    if not info:
        return dict(status="incomplete",reason="事件来源被截断或近似，不能判断首次进入或入组")
    return dict(status="ok",observation_end=info["cutoff"].isoformat(timespec="milliseconds")+"Z" if info["cutoff"] else None,
        observation_explicit=info["observation_explicit"],timezone=info["timezone"],
        reason="只按已载入数据的首次事件归属"+("；未设置截止，按最后可见时间判断观察机会" if not info["observation_explicit"] else ""),
        **{k:info[k] for k in ("missing_key","bad_time","bad_action")})


def _percent(n,d):
    return n*100/d if d else None


def funnel(data,p):
    steps=p.get("event_steps") or []
    if not isinstance(steps,list) or not 2<=len(steps)<=8 or any(not isinstance(s,str) or not s.strip() or s!=s.strip() for s in steps):
        raise ValueError("需配置 2 至 8 个有顺序的事件名称")
    window=cap(p,"window_hours",24,1,24*90)*HOUR
    streams,info=events_from(data,p)
    result=notes(info)
    if not streams:
        return dict(result,rows=[])
    overall={"counts":[0]*len(steps),"pending":0}
    cohorts=defaultdict(lambda:{"counts":[0]*len(steps),"pending":0})
    for events in streams.values():
        starts=[e for e in events if e[1]==steps[0]]
        if not starts:
            continue
        begin=starts[0][0]
        valid_channels={str(c) if c is not None and c!="" else None for t,_,c in starts if t==begin}
        only=next(iter(valid_channels)) if len(valid_channels)==1 else None
        channel=("source",only) if only is not None else ("ambiguous",None) if len(valid_channels)>1 else ("missing",None)
        last=begin
        n=1
        for t,a,_ in events:
            if t>begin+window:
                break
            if n<len(steps) and t>last and a==steps[n]:
                n+=1
                last=t
        waiting=n<len(steps) and info["cutoff"]<begin+window
        for stats in (overall,cohorts[channel]):
            for i in range(n):
                stats["counts"][i]+=1
            stats["pending"]+=int(waiting)
    out=[]
    labels={"all":"全部","missing":"入口渠道缺失","ambiguous":"同一时刻入口渠道冲突"}
    for (kind,name),g in [(("all",None),overall),*sorted(cohorts.items(),key=lambda i:(i[0][0],str(i[0][1])))]:
        start=g["counts"][0]
        for idx,(stage,n) in enumerate(zip(steps,g["counts"])):
            prev=g["counts"][idx-1] if idx else start
            out.append(dict(group=name if kind=="source" else labels[kind],group_type=kind,step=stage,step_index=idx+1,
                 count=n,entered=start,step_pct=_percent(n,prev),overall_pct=_percent(n,start),
                 pending=g["pending"],final_count=g["counts"][-1],final_pct=_percent(g["counts"][-1],start)))
    return dict(result,rows=out,entity_count=overall["counts"][0],pending=overall["pending"],
        final_count=overall["counts"][-1],final_pct=_percent(overall["counts"][-1],overall["counts"][0]),
        scope="分母为首个合格起点；待观察单列，当前率不代表最终率")


def cohort(data,p):
    reg,active=(p.get(k) for k in ("register_event","retained_event"))
    if not isinstance(reg,str) or not reg.strip() or not isinstance(active,str) or not active.strip() or reg==active:
        raise ValueError("注册和回访须是不同的非空事件")
    grain=p.get("grain","day")
    start=p.get("week_start","mon")
    if grain not in {"day","week"} or start not in {"mon","sun"}:
        raise ValueError("留存粒度仅支持日或自然周，周首只能选周一或周日")
    n=cap(p,"max_age",7,1,60)
    streams,info=events_from(data,p)
    result=notes(info)
    if not streams:
        return dict(result,rows=[])
    step=DAY if grain=="day" else DAY*7
    def local_bucket(t:datetime)->date:
        d=(t+info["offset"]).date()
        return d if grain=="day" else d-timedelta(days=(d.weekday()-(6 if start=="sun" else 0))%7)
    members=defaultdict(int)
    active_counts=defaultdict(int)
    for events in streams.values():
        begins=[t for t,a,_ in events if a==reg]
        if not begins:
            continue
        earliest=begins[0]
        group=local_bucket(earliest)
        members[group]+=1
        # Repeated activity in the same period only contributes once per entity.
        ages={(local_bucket(t)-group)//step for t,a,_ in events if a==active and t>=earliest}
        for age in ages:
            if 0<=age<=n:
                active_counts[group,age]+=1
    rows=[]
    for g,size in sorted(members.items()):
        for age in range(n+1):
            period=g+age*step
            period_end=datetime.combine(period+step,time())-info["offset"]-timedelta(milliseconds=1)
            observed=period_end<=info["cutoff"]
            v=active_counts[g,age]
            rows.append(dict(cohort=g.isoformat(),age=age,cohort_size=size,retained=v if observed else None,
                retention_rate=_percent(v,size) if observed else None,observation_status="complete" if observed else "pending",
                period=period.isoformat()))
    return dict(result,rows=rows,cohort_count=len(members),entity_count=sum(members.values()),grain=grain,
                week_start=start,scope="只按首个注册归组，注册前活跃不参与；留存分母为原组人数")


class EntryFunnel:
    module="entry_channel_funnel"
    PARAM_SCHEMA={**SCHEMA,
        "entry_channel_field":docs("string","起点事件的渠道字段",True),
        "event_steps":docs("array","按顺序填写事件名，逗号分隔",True,itemType="string"),
        "window_hours":docs("integer","首个入口起算的最长小时数",True,default=24)}
    PARAM_KEYS=tuple(PARAM_SCHEMA)

    def build_analysis(self,definition):
        if definition.inputs:
            raise ValueError("入口漏斗需要当前数据集的完整事件键")
        return query(definition.params,True)

    def build_query(self,definition,context):
        return None

    def normalize(self,definition,response,context):
        return funnel(response,definition.params)


class EventRetention:
    module="event_retention"
    PARAM_SCHEMA={**SCHEMA,
        "register_event":docs("string","入组事件名",True),
        "retained_event":docs("string","回访事件名",True),
        "grain":docs("enum","观察周期",True,default="day",options=["day","week"]),
        "week_start":docs("enum","自然周首日",False,default="mon",options=["mon","sun"]),
        "max_age":docs("integer","相对周期上限",True,default=7)}
    PARAM_KEYS=tuple(PARAM_SCHEMA)

    def build_analysis(self,definition):
        if definition.inputs:
            raise ValueError("短周期留存需要当前数据集的完整事件键")
        return query(definition.params)

    def build_query(self,definition,context):
        return None

    def normalize(self,definition,response,context):
        return cohort(response,definition.params)
