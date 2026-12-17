"""Deterministic checks for a confirmed archived-report continuation.

Only inspect explicitly current claims in the formal report. Patch a proven
block/substring, never search and replace a number throughout a report.
"""
from __future__ import annotations

import hashlib
import json
import re
from copy import deepcopy
from dataclasses import dataclass
from datetime import date
from decimal import Decimal, ROUND_HALF_UP
from typing import Any, Literal, TYPE_CHECKING

from pydantic import BaseModel

if TYPE_CHECKING:
    from terminator.report_period_facts import PeriodFacts


_RULES = 'archive-delivery-v1'
_RATE = re.compile(r'(?P<label>本期(?:全区)?投诉率|全区本期投诉率)(?:为|是|[:：])?\s*(?:\*\*)?(?P<value>\d{1,3}(?:\.\d{1,4})?)[%％](?:\*\*)?')
_DATE = re.compile(r'(?:实际)?统计截至\s*(?P<value>\d{4}\s*年\s*\d{1,2}\s*月\s*\d{1,2}\s*日|\d{4}-\d{2}-\d{2})')
_DELTA = re.compile(r'(?P<subject>本期(?:全区)?投诉率|全区投诉率)?(?:环比|较上月|相较上期)\s*(?P<change>(?P<direction>上升|增加|下降|减少)\s*(?P<value>\d{1,3}(?:\.\d{1,4})?)\s*(?:个百分点|[%％])|持平)')
_TOTAL = re.compile(r'(?:完整|全部)门店投诉(?:订单)?\s*(?:合计|共计)\s*(?P<value>[\d,]+)\s*(?:单|笔)')
_CAUSAL = re.compile(r'(?:流程优化已见效|(?:流程|服务)优化(?:带来|导致|促使)投诉率下降)')
_HISTORICAL = re.compile(r'上期原话|原件记录|历史静态|上月原文|明确保留原文')
_DETAIL_SCOPE = re.compile(r'门店(?:内|组|[一二三四五六七八九十])?|分店|店铺|[㐀-鿿]{1,12}店|单店|分组|片区|样本')
_OTHER_MEASURE = re.compile(r'营收|营业额|销量|满意度|首次响应|响应用时|订单量')
_ARCHIVE_SCOPE = re.compile(r'上月|上期|历史|归档|原件|原文|基期')
_CURRENT_SCOPE = re.compile(r'本期|本月|当前')


def _prefix(text, start):
    return re.split(r'[。！？；!?;\n]',text[:start])[-1].strip()


def _same_current_scope(prefix, *, named_whole_area):
    # A current whole-area clause can follow a historical comparison. Bare
    # language next to a named store or older period is not enough to assert a conflict.
    if _DETAIL_SCOPE.search(prefix) and not named_whole_area:
        return False
    older=list(_ARCHIVE_SCOPE.finditer(prefix))
    if older:
        current=list(_CURRENT_SCOPE.finditer(prefix))
        comparison=bool(re.search(r'(?:比|较|与)上[月期](?:相比|对照)?[，,]?$',prefix))
        return comparison or bool(current and current[-1].start()>older[-1].start())
    return True


def stamp(*parts: Any) -> str:
    serial = json.dumps((_RULES,*parts),sort_keys=True,ensure_ascii=False,separators=(',',':'),allow_nan=False)
    return hashlib.sha256(serial.encode()).hexdigest()


@dataclass(frozen=True)
class OrderFacts:
    month: str
    total: int
    complaints: int

    @property
    def percent(self) -> Decimal:
        return Decimal(100) * self.complaints / self.total


@dataclass(frozen=True)
class Subject:
    prior: OrderFacts | None
    current: OrderFacts
    through: date
    comparable: bool
    facts: dict[str, PeriodFacts]
    complete_stores: bool
    store_total: int | None
    store_complaints: int | None
    live_metric: str
    rate_metric: str
    store_link_conflict: bool = False


class DeliveryPatch(BaseModel):
    section: str
    block: tuple[int,...]
    start: int
    end: int
    expected: str
    replacement: str
    # The renderer only expands variables in typed templates.
    metric: str = ''


class DeliveryCheck(BaseModel):
    id: str
    kind: Literal['required','suggested']
    rule: str
    title: str
    detail: str
    reference: str = ''
    location: str = ''
    disclosure: bool = False
    patch: DeliveryPatch | None = None


def _quantize(value: Decimal, digits: int) -> Decimal:
    return value.quantize(Decimal(1).scaleb(-digits),rounding=ROUND_HALF_UP)


def _blocks(parts, scoped):
    templates=parts.get('render',{}).get('content_templates') or {}
    def walk(seq, prefix=()):
        for i, item in enumerate(seq or []):
            if not isinstance(item,dict):
                continue
            path=(*prefix,i)
            if item.get('type')=='row':
                yield from walk(item.get('blocks'),path)
            elif item.get('type') in ('text','template') and isinstance(item.get('text'),str):
                if not _HISTORICAL.search(item['text']):
                    yield path,item
    for section_id in scoped:
        if section_id.startswith('history_') or section_id in ('handoff_period_facts','judgment_archive'):
            continue
        section=(templates.get('sections') or {}).get(section_id) or {}
        for path,block in walk(section.get('blocks')):
            yield section_id,path,block


def _section_titles(parts):
    return {str(s['id']):f'{c.get("title","")} / {s.get("title","")}'.strip(' /')
            for c in parts.get('report',{}).get('chapters',[]) for s in c.get('sections',[]) if s.get('id')}


def review_items(parts: dict, facts: Subject) -> list[DeliveryCheck]:
    current=facts.current
    prior=facts.prior
    source=f'{current.month} 全区去重：{current.complaints:,}/{current.total:,}，{_quantize(current.percent,2)}%'
    scope=_section_titles(parts)
    sections={section['id']:set(section.get('metrics') or [])
              for chapter in parts.get('report',{}).get('chapters',[])
              for section in chapter.get('sections',[]) if section.get('id')}
    checks=[]
    def add(rule,kind,title,detail,reference='',location='',path=(),match=None,replacement='',metric='',disclosure=False):
        patch=None
        if match:
            text,a,b,expected=match
            patch=DeliveryPatch(section=location,block=path,start=a,end=b,expected=text, replacement=replacement,metric=metric)
            assert text[a:b]==expected
        checks.append(DeliveryCheck(id=stamp(rule,location,path,match[1] if match else -1)[:24],kind=kind,rule=rule,
                            title=title,detail=detail,reference=reference,location=scope.get(location,location),
                            disclosure=disclosure,patch=patch))
    for section,path,block in _blocks(parts,scope):
        text=block['text']
        # Replacing a numeric literal with a different template's variables could
        # break other bound values. Only a plain-text claim (or text without live tokens) is writable.
        can_bind=not block.get('metric') or block.get('metric')==facts.rate_metric or '{' not in text
        title=scope.get(section,'')
        whole_area=(section=='live_stats' or facts.rate_metric in sections.get(section,set())) and (
            '全区' in title or not _DETAIL_SCOPE.search(title)
        )
        for m in _RATE.finditer(text):
            named_whole_area='全区' in m.group('label')
            if not (named_whole_area or whole_area) or not _same_current_scope(_prefix(text,m.start()),named_whole_area=named_whole_area):
                continue
            value=m.group('value')
            shown=Decimal(value)
            places=len(value.partition('.')[2])
            if _quantize(current.percent,places)==shown:
                continue
            gap=_quantize(abs(shown-current.percent),max(2,places))
            # Replace the complete rendered literal so the live value's own percent sign is not doubled.
            a=m.start('value')
            b=m.end('value')+1
            add('rate','required','同口径本期投诉率不一致',
                f'手填 {value}% 与本期全区实际相差 {gap} 个百分点',source,
                section,path,(text,a,b,text[a:b]) if can_bind else None,'{shown}',facts.rate_metric)
        for m in _DATE.finditer(text):
            prefix=_prefix(text,m.start())
            if not (whole_area or _CURRENT_SCOPE.search(prefix)):
                continue
            older=list(_ARCHIVE_SCOPE.finditer(prefix))
            current_mentions=list(_CURRENT_SCOPE.finditer(prefix))
            if older and not (current_mentions and current_mentions[-1].start()>older[-1].start()):
                continue
            value=m.group('value')
            nums=list(map(int,re.findall(r'\d+',value)))
            try:
                if date(*nums)==facts.through:
                    continue
            except ValueError:
                pass
            cutoff=f'{facts.through.year} 年 {facts.through.month} 月 {facts.through.day} 日'
            a,b=m.span('value')
            add('cutoff','required','本期统计截止日不一致',f'当前表内最晚有效订单日期：{cutoff}',
                f'{current.month} 当前数据的实际截止日',section,path,(text,a,b,value),cutoff)
        for m in _DELTA.finditer(text):
            prefix=_prefix(text,m.start())
            explicit=m.group('subject')
            if not _same_current_scope(prefix,named_whole_area=bool(explicit and '全区' in explicit)):
                continue
            if not explicit:
                earlier=text[:m.start()].rstrip('。！？；!?;\n ，,：:')
                previous=_prefix(earlier,len(earlier))
                if not whole_area or prefix.strip(' ，,：:') or _DETAIL_SCOPE.search(previous) or _OTHER_MEASURE.search(previous):
                    continue
            if not (facts.comparable and prior and prior.total):
                a,b=m.span('change')
                add('direction','required','缺少同口径对照，无法核实环比',
                    '核对两期范围或披露无法比较，不以零填补',
                    location=section,path=path,match=(text,a,b,text[a:b]),replacement='无法核实',disclosure=True)
                continue
            diff=_quantize(current.percent-prior.percent,2)
            accurate='持平' if diff==0 else f'{"下降" if diff<0 else "上升"} {abs(diff)} 个百分点'
            old=m.group('change')
            amount=m.group('value')
            correct_polarity=m.group('direction') in (('下降','减少') if diff<0 else ('上升','增加'))
            if (diff==0 and old=='持平') or (diff!=0 and amount and correct_polarity and
                   Decimal(amount)==abs(diff) and old.endswith('个百分点')):
                continue
            a,b=m.span('change')
            add('direction','required','环比方向或单位不一致',f'应为“{accurate}”',
                f'{prior.month} {_quantize(prior.percent,2)}% → {source}',section,path,(text,a,b,old),accurate)
        if facts.complete_stores and facts.store_complaints is not None:
            for m in _TOTAL.finditer(text):
                value=m.group('value')
                if int(value.replace(',',''))==facts.store_complaints:
                    continue
                a,b=m.span('value')
                add('store-total','required','完整门店表投诉合计不一致',
                    f'手填合计 {value}，完整门店同口径明细合计 {facts.store_complaints}',
                    source,section,path,(text,a,b,value),str(facts.store_complaints))
        for m in _CAUSAL.finditer(text):
            add('causal','suggested','复核流程效果的判断',
                '投诉率变化本身不能证明原因。原话保留，由经办人记录复核意见。',source,section)
            break
    if facts.complete_stores and (facts.store_link_conflict or (facts.store_total,facts.store_complaints)!=(current.total,current.complaints)):
        add('store-coverage','required','完整门店明细与全区不能对账',
            '同口径完整门店要求各店互斥且覆盖全区；核实重复或未归属，不能按门店百分比平均。',source)
    current_facts=facts.facts.get(current.month)
    old_facts=facts.facts.get(prior.month) if prior else None
    if not current_facts or current_facts.callback.status!='recorded':
        add('callback','required','本期缺少可核实的回访依据',
            '处理方式为如实披露；缺数不填零，也不沿用上期满意度。',current.month,disclosure=True)
    if current_facts and old_facts:
        a,b=old_facts.response,current_facts.response
        if a.status==b.status=='recorded' and a.value!=b.value:
            def description(period,fact):
                counts=(f"；{fact.numerator}/{fact.denominator} 达标（{_quantize(Decimal(100)*fact.numerator/fact.denominator,2)}%，{fact.count_source}）"
                        if fact.numerator is not None and fact.denominator else "；没有已核实的达标分子/分母")
                return f"{period} {fact.value} 分钟（{fact.source}）"+counts
            add('threshold','suggested','首次响应时限口径变化',
                f'{description(prior.month,a)}；{description(current.month,b)}。分别呈现，不作直接比较。')
    return list({item.id:item for item in checks}.values())


def apply_patches(parts, checks, accepted):
    parts=deepcopy(parts)
    emitted = {}
    for check in checks:
        if check.id not in accepted or not check.patch:
            continue
        p=check.patch
        emitted.setdefault((p.section,p.block),[]).append(p)
    sections=parts['render']['content_templates']['sections']
    for (section,path),patches in emitted.items():
        blocks=sections[section]['blocks']
        for i in path[:-1]:
            blocks=blocks[i]['blocks']
        block=blocks[path[-1]]
        text=block['text']
        for p in sorted(patches,key=lambda p:p.start,reverse=True):
            if block['text']!=p.expected:
                raise ValueError('复查位置已改写，必须重新核对')
            text=text[:p.start]+p.replacement+text[p.end:]
            if p.metric:
                block.update(type='template',metric=p.metric)
        block['text']=text
        metric=block.get('metric')
        if metric:
            for chapter in parts['report'].get('chapters',[]):
                for spec in chapter.get('sections',[]):
                    if spec.get('id')==section and metric not in spec.setdefault('metrics',[]):
                        spec['metrics'].append(metric)
    return parts


def order_definition(parts, month):
    from terminator.report_profile_handoff import LIVE_METRIC, RATE_METRIC, ORDER_MODULE, RATE_MODULE

    data=parts['data']
    if data.get('target_month') not in (None,'',month) or data.get('date_field')!='order_date':
        raise ValueError('正式交接版本的报告月份或日期口径已改变')
    defs={m['id']:m for m in parts['metrics'].get('metrics',[])}
    base=defs.get(LIVE_METRIC,{})
    rate=defs.get(RATE_METRIC,{})
    if (base.get('module')!=ORDER_MODULE or rate.get('module')!=RATE_MODULE
        or base.get('conversion_object_field')!='order_id' or base.get('base_field')!='order_status'
        or base.get('base_op')!='ne' or base.get('conversion_field')!='complaint_flag'
        or base.get('conversion_op')!='eq' or rate.get('formula_expression')!='complaints / valid'
        or rate.get('inputs')!={'complaints':LIVE_METRIC,'valid':LIVE_METRIC}
        or not rate.get('formula_percent') or rate.get('formula_bindings')!=['complaints=convertedObjects','valid=baseObjects']):
        raise ValueError('正式报告的订单公式已改变，现有检查不能冒充通过')
    rejected=base.get('base_value')
    flagged=base.get('conversion_value')
    if not isinstance(rejected,str) or not isinstance(flagged,str) or not rejected or not flagged:
        raise ValueError('正式报告缺少有效订单/投诉标记')
    return rejected, flagged


def measured_subject(parts, snap, month, prior, comparable, facts):
    """A frozen DuckDB snapshot, not preview/cache/examples, supplies current evidence."""
    from contextlib import closing
    from terminator.analysis.portable.duckdb import projected_batches
    from terminator.analysis.portable.query import primary_query
    from terminator.report_profile_handoff import LIVE_METRIC, RATE_METRIC

    rejected, flagged = order_definition(parts, month)
    data = parts['data']
    base = next(m for m in parts['metrics']['metrics'] if m['id'] == LIVE_METRIC)
    counts=set()
    complaints=set()
    shops={}
    unknown=False
    overlaps=False
    through=None
    store='store_name' in snap.schema
    fields=['order_id','order_status','complaint_flag','order_date']+(['store_name'] if store else [])
    query=primary_query({'data_profile':data})
    with closing(projected_batches(snap,fields,query)) as pages:
        for page in pages:
            for order,status,flag,day,*rest in page:
                if status==rejected or not order or day is None:
                    continue
                if day.isoformat()[:7]!=month:
                    raise ValueError('本期明细存在范围外日期，先核对统计期间')
                through=max(through,day) if through else day
                counts.add(order)
                if flag==flagged:
                    complaints.add(order)
                if store:
                    shop=rest[0]
                    if not shop:
                        unknown=True
                    elif shops.setdefault(order,shop)!=shop:
                        overlaps=True
    if not counts or through is None:
        raise ValueError('正式报告没有可核实的本期真实订单')
    complete=store
    covered=set(shops)
    # The frozen historical denominator was not filtered on newly added dimensions.
    confirmed_filter={'field':'order_status','op':'ne','value':rejected}
    comparable=comparable and data.get('row_filters',[])==[confirmed_filter] and not base.get('scope')
    return Subject(prior,OrderFacts(month,len(counts),len(complaints)),through,comparable,facts,complete,
                   len(covered) if complete else None,len(covered&complaints) if complete else None,LIVE_METRIC,RATE_METRIC,unknown or overlaps)


def carry_rate_links(parts, subject, items, saved, old_decisions):
    """A stable reference may survive new underlying data, never a rewritten sentence.

    Keep the binding, but require a new delivery review and never retain the old
    amount, comparison, missing-data disclosure or signed artifact.
    """
    projected=list(items)
    accepted={}
    by_id={item.id:item for item in items}
    for old in saved:
        patch=old.patch
        if old.rule!='rate' or not patch or patch.metric!=subject.rate_metric or old_decisions.get(old.id)!='apply':
            continue
        section=parts.get('render',{}).get('content_templates',{}).get('sections',{}).get(patch.section,{})
        blocks=section.get('blocks') or []
        try:
            for index in patch.block[:-1]:
                blocks=blocks[index]['blocks']
            block=blocks[patch.block[-1]]
        except (IndexError,KeyError,TypeError):
            continue
        if block.get('text')!=patch.expected or block.get('type') not in ('template','text'):
            continue
        replacement=by_id.get(old.id)
        if replacement and replacement.patch!=patch:
            continue
        if not replacement:
            current=subject.current
            projected.append(old.model_copy(update={
                'title':'已绑定本期真实投诉率',
                'detail':'沿用已经确认且原文未变化的指标引用；本期交付仍需重新复查。',
                'reference':f'{current.month} 全区去重：{current.complaints:,}/{current.total:,}，{_quantize(current.percent,2)}%',
            }))
        accepted[old.id]='apply'
    return projected,accepted
