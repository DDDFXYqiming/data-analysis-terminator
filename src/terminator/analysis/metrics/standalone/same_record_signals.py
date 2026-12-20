"""Literal, bounded predicates shared by authorized record audits; never output text."""
from __future__ import annotations

from terminator.analysis.metrics.standalone.contributions import docs

MAX_TEXT = 4_096
MAX_SCOPE_GROUPS = 100_000
DUPLICATE_MODE = "duplicate_joint_review"
DURATION_MODE = "duration_joint_review"
DUPLICATE_PARAMS = {
    DUPLICATE_MODE: docs("boolean", "按同一原文组核对跨月、不同号和正文信号，不输出明细"),
    "duplicate_joint_fragment": docs("string", "可选：组内正文含指定字面词，不在成品输出"),
    "duplicate_joint_short_max": docs("integer", "短文本最大字符数（含），1–90"),
    "duplicate_joint_public_regions": docs("array", "显式允许出现在成品的地区名称", itemType="string"),
    "duplicate_joint_public_themes": docs("array", "显式允许出现在成品的主题名称", itemType="string"),
}
DURATION_PARAMS = {
    DURATION_MODE: docs("boolean", "同条记录交叉核对时间和正文信号，不输出明细"),
    "duration_joint_time_condition": docs("enum", "可选：将业务时区的时点分钟数与已绑定账期的月号比较",
                                          options=["minute_equals_period_month"]),
    "duration_joint_content_field": docs("string", "观察正文的字段（不输出）",fieldType="any"),
    "duration_joint_fragment": docs("string", "只按字面包含该词，不在成品输出"),
    "duration_joint_short_max": docs("integer", "短文本最大字符数（含），1–90"),
    "duration_joint_unmatched_field": docs("string", "若选计交叉，绑定明确的未命中状态字段",fieldType="any"),
    "duration_joint_unmatched_values": docs("array", "明确判为未命中的值；空或其他值不判未命中",itemType="string"),
    "duration_joint_matched_values": docs("array", "明确判为已命中的值，用于区分真零与未知",itemType="string"),
    "duration_joint_public_regions": docs("array", "显式允许出现在成品的地区名称", itemType="string"),
}


def string(value, limit):
    return isinstance(value, str) and value.strip() == value and 0 < len(value) <= limit and value.isprintable()


def check_terms(params, prefix):
    fragment = params.get(prefix + "fragment")
    length = params.get(prefix + "short_max")
    if (fragment is not None and not string(fragment, 120)
            or length is not None and (type(length) is not int or not 1 <= length <= 90)):
        raise ValueError("短文本阈值须为 1–90，字面词须为 1–120 字符的普通文本")
    return fragment, length


def allowed_labels(params, key):
    values = params.get(key, [])
    if not isinstance(values, list) or len(values) > 100 or not all(string(x, 80) for x in values):
        raise ValueError("请选择最多 100 个确认为可公开的组显示名称")
    return frozenset(values)


def display_labels(known, allowed):
    hidden = sorted({s for s in known if s is not None and s not in allowed})
    output, i = {s:s for s in allowed}, 0
    for value in hidden:
        while True:
            i += 1
            alias = f"未公开组 {i:03d}"
            if alias not in allowed:
                break
        output[value] = alias
    return output


def is_short(text, ceiling):
    return len(text) <= ceiling


def literal_signals(raw, fragment, ceiling):
    if not isinstance(raw, str) or not raw.strip():
        return None, None
    if len(raw) > MAX_TEXT:
        raise ValueError("输入文本超出观察上限，未生成部分同记录统计")
    text = raw.strip()
    return (fragment in text if fragment is not None else None,
            is_short(text, ceiling) if ceiling is not None else None)


def enabled(params, mode, schema):
    flag = params.get(mode, False)
    if type(flag) is not bool or (not flag and any(k!=mode and k in params for k in schema)):
        raise ValueError("请显式开启同记录核对后再绑定条件")
    return flag


class DurationJoint:
    def __init__(self, params, profile=None):
        if params.get("scope","default")!="default":
            raise ValueError("同记录质量只统计本方案授权范围")
        self.fragment,self.ceiling=check_terms(params,"duration_joint_")
        self.content=params.get("duration_joint_content_field")
        self.flag=params.get("duration_joint_unmatched_field")
        self.regions=allowed_labels(params,"duration_joint_public_regions")
        self.time_condition=params.get("duration_joint_time_condition")
        region=params.get("duration_region_field")
        month=params.get("duration_month_field")
        unmatched=params.get("duration_joint_unmatched_values",[])
        matched=params.get("duration_joint_matched_values",[])
        has_text=self.fragment is not None or self.ceiling is not None
        if ((not has_text and self.time_condition is None) or not string(region,255) or not string(month,255)
                or has_text != bool(self.content) or self.content is not None and not string(self.content,255)
                or self.time_condition not in (None,"minute_equals_period_month")):
            raise ValueError("同记录核对请选择业务月份和地区，并配置明确时点或字面条件")
        if (any(not isinstance(values,list) or len(values)>32 or not all(string(x,80) for x in values)
                for values in (unmatched,matched)) or bool(self.flag)!=bool(unmatched and matched)
                or self.flag and (not string(self.flag,255) or self.fragment is None or set(unmatched)&set(matched))
                or not self.flag and (unmatched or matched)):
            raise ValueError("文本且未命中须配置独立状态字段、互斥的命中／未命中值和字面词")
        if profile is not None:
            known=profile.get("field_types") or {}
            if any(not f or f not in known for f in (region,month,params.get("duration_start_field"),params.get("duration_end_field"),*self.fields())):
                raise ValueError("同记录核对字段必须来自当前已声明且授权的方案")
            if self.content and known[self.content] not in {"text","keyword","string"}:
                raise ValueError("字面条件只能读取既有文本列")
        self.unmatched,self.matched=frozenset(unmatched),frozenset(matched)
        self.groups={}

    def fields(self):
        return [v for v in (self.content,self.flag) if v]

    def add(self, region, period, local_start, local_end, source, label):
        from collections import Counter
        key=(region,period)
        if key not in self.groups:
            if len(self.groups)>=MAX_SCOPE_GROUPS:
                raise ValueError("同记录核对分组超出上限，未生成部分汇总")
            self.groups[key]=Counter()
        counts=self.groups[key]
        counts["observed"]+=1
        if self.content:
            raw=source(self.content)
            hit,short=literal_signals(raw,self.fragment,self.ceiling)
            if hit is not None or short is not None:
                counts["text_valid"]+=1
                counts["fragment_count"]+=hit is True
                counts["short_lines"]+=short is True
            elif self.content:
                counts["text_unknown"]+=1
            if hit and self.flag:
                state=label(source(self.flag))
                if state in self.unmatched or state in self.matched:
                    counts["fragment_status_known"]+=1
                    counts["fragment_unmatched"]+=state in self.unmatched
                else:
                    counts["fragment_status_unknown"]+=1
        if self.time_condition:
            # Period is the previously normalized explicitly bound business month,
            # not the timestamp's own month or a wall-clock processing time.
            for key,dt in (("start",local_start),("end",local_end)):
                if period and dt is not None:
                    counts[key+"_known"]+=1
                    counts[key+"_minute_matches"]+=dt.minute==int(period[-2:])
                else:
                    counts[key+"_unknown"]+=1

    def finish(self):
        aliases=display_labels((region for region,_ in self.groups),self.regions)
        rows=[]
        for (region,month),c in sorted(self.groups.items(),key=lambda item:tuple(k or "" for k in item[0])):
            row={"region":aliases.get(region),"month":month,"observed":c["observed"]}
            for condition,key in ((self.content,"text_valid"),(self.content,"text_unknown"),
                                  (self.flag,"fragment_status_known"),(self.flag,"fragment_status_unknown")):
                row[key]=c[key] if condition else None
            row["fragment_count"]=c["fragment_count"] if self.fragment and c["text_valid"] else None
            row["short_lines"]=c["short_lines"] if self.ceiling is not None and c["text_valid"] else None
            row["fragment_unmatched"]=(c["fragment_unmatched"] if self.flag and
                (c["fragment_status_known"] or c["text_valid"] and not c["fragment_count"]) else None)
            for key in ("start","end"):
                row[key+"_known"]=c[key+"_known"] if self.time_condition else None
                row[key+"_unknown"]=c[key+"_unknown"] if self.time_condition else None
                row[key+"_minute_matches"]=c[key+"_minute_matches"] if c[key+"_known"] else None
            rows.append(row)
        return rows
