from datetime import date

from terminator.report_delivery_review import OrderFacts, Subject, apply_patches, review_items
from terminator.api import app  # Initialize the service before low-level materials imports.
from terminator.report_period_facts import PeriodFact, PeriodFacts


def sample(text, *, callback=PeriodFact(), previous=273, through=date(2026,6,30), compare=True, complete=True):
    parts={'report':{'chapters':[{'title':'服务质量','sections':[{'id':'quality','title':'本期结论','metrics':['orders','rate']}]}]},
           'render':{'content_templates':{'sections':{'quality':{'blocks':[
               {'type':'text','text':t} for t in text]}}}}}
    facts={'2026-05':PeriodFacts(response=PeriodFact(status='recorded',value='30'),callback=PeriodFact(status='recorded',value='96')),
           '2026-06':PeriodFacts(response=PeriodFact(status='recorded',value='15'),callback=callback)}
    subject=Subject(OrderFacts('2026-05',10000,previous),OrderFacts('2026-06',10000,231),through,
                    compare,facts,complete,10000,231,'orders','rate')
    return parts,subject


def test_original_six_and_scoped_corrections():
    parts,facts=sample(['本期投诉率为 2.35%。','本期门店表统计截至 2026 年 5 月 31 日。',
                        '本期投诉率环比上升 0.42 个百分点。','服务流程优化已见效。',
                        '滨江店 3.10%，上月全区投诉率 2.73%。','本期投诉率为 2.3%。',
                        '完整门店投诉订单合计 231 单，报告留存日 7 月 1 日。'])
    items=review_items(parts,facts)
    assert [x.rule for x in items if x.kind=='required']==['rate','cutoff','direction','callback']
    assert {x.rule for x in items if x.kind=='suggested'}=={'threshold','causal'}
    assert '0.04 个百分点' in items[0].detail
    fixed=apply_patches(parts,items,{x.id for x in items})
    blocks=fixed['render']['content_templates']['sections']['quality']['blocks']
    assert blocks[0]=={'type':'template','metric':'rate','text':'本期投诉率为 {shown}。'}
    assert blocks[1]['text']=='本期门店表统计截至 2026 年 6 月 30 日。'
    assert blocks[2]['text']=='本期投诉率环比下降 0.42 个百分点。'
    assert [b['text'] for b in blocks[3:]]==[b['text'] for b in parts['render']['content_templates']['sections']['quality']['blocks'][3:]]


def test_half_month_zero_and_no_unverified_direction_or_top_two():
    parts,facts=sample(['本期统计截至 2026-05-31；环比上升 0.42 个百分点。',
                        '完整门店投诉共计 230 单。','前两店投诉共计 114 单。'],
                       callback=PeriodFact(status='recorded',value='0'),through=date(2026,6,15),compare=False)
    items=review_items(parts,facts)
    assert not any(x.rule=='callback' for x in items)
    assert next(x for x in items if x.rule=='direction').patch.replacement=='无法核实'
    assert next(x for x in items if x.rule=='cutoff').patch.replacement=='2026 年 6 月 15 日'
    assert [x.patch.replacement for x in items if x.rule=='store-total']==['231']


def test_period_counts_stay_explicit_missing_and_zero_not_the_same():
    from terminator.report_period_facts import read_fact_attachment, period_values
    from pytest import raises
    headers='月份,首次响应时限（分钟）,首次响应达标单数,首次响应适用单数,满意回访数,有效回访数\n'
    result=read_fact_attachment('汇总.csv',(headers+'2026-06,15,189,231,0,100\n').encode(),'2026-06')
    actual=period_values([],{'name':'汇总.csv','values':result},'2026-06')
    assert (actual.response.value,actual.response.numerator,actual.response.denominator)==('15',189,231)
    assert (actual.callback.value,actual.callback.numerator,actual.callback.denominator)==('0',0,100)
    missing=read_fact_attachment('未提供.csv',(headers+'2026-06,15,,,,\n').encode(),'2026-06')
    old=period_values([],{'name':'未提供.csv','values':missing},'2026-06')
    assert old.response.numerator is None and old.response.denominator is None and old.callback.status=='missing'
    different=read_fact_attachment('新版.csv',(headers+'2026-06,15,189,231,95,100\n').encode(),'2026-06')
    actual=period_values([],{'name':'新版.csv','values':different},'2026-06')
    assert actual.callback.value=='95'
    with raises(ValueError):
        read_fact_attachment('坏分母.csv',(headers+'2026-06,15,189,231,0,0\n').encode(),'2026-06')


def test_stable_reference_survives_new_same_scope_data_but_not_manual_rewrite():
    from dataclasses import replace
    from terminator.report_delivery_review import carry_rate_links
    parts,subject=sample(['本期投诉率为 2.35%。'])
    old=review_items(parts,subject)
    rate=next(item for item in old if item.rule=='rate')
    newer=replace(subject,current=OrderFacts('2026-06',10000,250))
    new=review_items(parts,newer)
    items,keep=carry_rate_links(parts,newer,new,old,{rate.id:'apply'})
    assert keep=={rate.id:'apply'}
    assert '2.50%' in next(item.reference for item in items if item.rule=='rate')
    rewritten,_=sample(['本期投诉率为 2.25%。'])
    assert carry_rate_links(rewritten,newer,review_items(rewritten,newer),old,{rate.id:'apply'})[1]=={}


def test_same_scope_never_rewrites_explicit_store_or_historical_period():
    parts,facts=sample(['滨江店本期投诉率为 3.10%。办完后回到正文。',
                       '孙庄分店，本期投诉率为 3.12%。环比上升 1.0 个百分点。',
                       '上月留存表统计截至 2026-05-31。',
                       '营收环比上升 1.0%；五月归档中写本期全区投诉率为 2.73%。',
                       '本期全区投诉率为 2.35%。', '本期投诉率环比上升 0.42 个百分点。'])
    items=review_items(parts,facts)
    assert [(x.rule,x.patch.block) for x in items if x.patch]==[('rate',(4,)),('direction',(5,))]
    # A bare phrase in another section with no confirmed whole-area metric has no reliable scope.
    parts['report']['chapters'][0]['sections'][0]['metrics']=[]
    parts['render']['content_templates']['sections']['quality']['blocks'].append({'type':'text','text':'本期投诉率 3.10%。'})
    items=review_items(parts,facts)
    assert all(x.patch.block!=(6,) for x in items if x.patch)


def test_bound_section_title_can_still_be_narrower_than_full_area():
    parts,facts=sample(['本期投诉率为 3.10%。','对照：本期全区投诉率为 2.35%。'])
    parts['report']['chapters'][0]['sections'][0]['title']='滨江店'
    items=review_items(parts,facts)
    assert [x.patch.block for x in items if x.rule=='rate']==[(1,)]


def test_archived_batch_requires_same_current_receipt_and_original_recipient_scope(tmp_path):
    import json
    import sqlite3
    from fastapi import FastAPI, HTTPException
    from fastapi.testclient import TestClient
    from tests.test_business_rules_384 import profile
    from terminator.api.batch_delivery import batch_router
    from terminator.api.report_delivery_routes import ArchiveBatchAuthorization, delivery_router

    name="history_1234567890abcdef"
    key="a"*32
    target,data,_=profile(tmp_path,name,declare=True,batch=True)
    data["history_origin"]=key
    data["batch_delivery"]["allowed"]=["hq","west","s2","s3"]
    config=target/"data.json"
    def save(**patch):
        config.write_text(json.dumps({**data,**patch},ensure_ascii=False),encoding="utf-8")
    save()

    db_file=tmp_path/"archive.sqlite3"
    def connect():
        db=sqlite3.connect(db_file)
        db.row_factory=sqlite3.Row
        return db
    def context(_db,_key):
        return target,"2026-06",3,{},None,False,{}
    def origin(_db,claim,actual):
        if claim!=key or actual!=name:
            raise HTTPException(409,"归档来源不匹配")
        return key

    gate=ArchiveBatchAuthorization()
    service=FastAPI()
    service.include_router(delivery_router(tmp_path,connect,context,lambda *_:{},batch_gate=gate,batch_origin=origin))
    service.include_router(batch_router(tmp_path/"profiles",tmp_path/"files",archive_check=gate))
    client=TestClient(service)
    base=f"/api/batch-reports/{name}"
    status=client.get(f"/{key}/delivery-check").json()
    basis=status["basis"]
    picks={"scope":["west"],"roles":["regional"]}
    assert client.post(base+"/review",json=picks).status_code==409
    with connect() as db:
        db.execute("INSERT INTO archive_delivery_review(draft,basis,status,job,files) VALUES(?,?,?,?,?)",
                   (key,basis,"checked","fixture-checked",json.dumps([{"id":"html-0","kind":"html","label":"report.html"}])))
    reviewed=client.post(base+"/review",json=picks)
    assert reviewed.is_success,reviewed.text
    draft=reviewed.json()
    assert len(draft["entries"])==1 and draft["entries"][0]["rows"]==4070
    nothing=client.post(base+"/review",json={**picks,"scope":["east"]})
    assert not nothing.json().get("token"),nothing.text

    save(target_month=202607)
    assert client.post(base+"/review",json=picks).status_code==409
    save(history_origin="b"*32)
    assert client.post(base+"/review",json=picks).status_code==409
    save(history_origin=None)
    assert client.post(base+"/review",json=picks).status_code==409
    save()
    # Changing the official check invalidates the old ticket even if report/data configs did not change.
    with connect() as db:
        db.execute("UPDATE archive_delivery_review SET job=? WHERE draft=?",("fixture-rechecked",key))
    entry=draft["entries"][0]["id"]
    token=draft["token"]
    assert client.get(f"{base}/preview/{token}/{entry}/html").status_code==409
    assert client.post(base+"/confirm",json={"token":token}).status_code==409
    assert client.post(base+"/review",json=picks).json().get("token")
