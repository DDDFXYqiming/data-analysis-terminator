import json
import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path

from fastapi import FastAPI
from fastapi.testclient import TestClient
import pytest

from terminator.api import app as _app  # initialize common profile dependencies
from terminator.api.report_evidence_routes import evidence_routes
from terminator.api import order_evidence_reference
from terminator.data import dataset
from terminator.report_evidence import current_points, display_line, store_id
from terminator.report_profile_handoff import LIVE_METRIC, RATE_METRIC


def fixture(tmp_path, raw):
    profile=tmp_path/'profiles'/'history_0123456789abcdef'
    profile.mkdir(parents=True)
    fields={'order_id':'keyword','order_status':'keyword','complaint_flag':'keyword','order_date':'date',
            'store_name':'keyword'}
    data={'engine':'duckdb','dataset_id':dataset.new_id(),'field_types':fields,'date_field':'order_date',
          'row_filters':[{'field':'order_status','op':'ne','value':'cancelled'}]}
    metrics=[
        {'id':LIVE_METRIC,'module':'object_conversion','conversion_object_field':'order_id',
         'base_field':'order_status','base_op':'ne','base_value':'cancelled','conversion_field':'complaint_flag',
         'conversion_op':'eq','conversion_value':'yes'},
        {'id':RATE_METRIC,'module':'metric_formula','formula_expression':'complaints / valid',
         'formula_bindings':['complaints=convertedObjects','valid=baseObjects'],'formula_percent':True,
         'inputs':{'complaints':LIVE_METRIC,'valid':LIVE_METRIC}},
    ]
    rows=[dict(zip(fields,(i,status,flag,'2026-06-20',store))) for i,status,flag,store in raw]
    dataset.publish_rows(profile,data,fields,lambda:(len(rows),iter(rows)),replace=True)
    return profile,{'metrics':{'metrics':metrics},'data':data},dataset.current(profile,data)


def test_exact_order_sets_and_zero(tmp_path):
    profile, parts, snapshot=fixture(tmp_path,[
        ('a','ok','yes','one'),('a','ok','yes','one'),('b','ok','no','two'),
        ('c','cancelled','yes','two'),('d','cancelled','no','three'),
    ])
    area,one,three,two=current_points(parts,snapshot,'2026-06',None)
    assert (area.total,area.cancelled,area.valid,area.complaints,area.duplicate_rows,area.rate)==(4,2,2,1,1,'50.00')
    assert one.store==store_id('one') and one.complaints==1
    assert two.cancelled==1 and two.complaints==0 and two.rate=='0.00'
    assert three.valid==0 and three.rate=='' and '无有效订单' in display_line(three)
    assert '1 ÷（4 − 2）= 50.00%' in display_line(area)
    with pytest.raises(ValueError):
        current_points(parts,snapshot,'2026-05',None)


def test_ambiguous_store_never_silently_narrows_area(tmp_path):
    _,parts,snapshot=fixture(tmp_path,[
        ('match','ok','yes','one'),('match','ok','no','two'),('other','ok','no','valid'),
    ])
    area, valid=current_points(parts,snapshot,'2026-06',None)
    assert (area.complaints,area.valid,valid.label)==(1,2,'valid')


def test_scoped_permission_and_conversation_reference(tmp_path,caplog):
    profile,parts,snap=fixture(tmp_path,[
        ('private-code-a','ok','yes','one'),('private-code-b','ok','yes','two'),('private-code-c','cancelled','no','two'),
    ])
    basis=['a'*64]
    def connect():
        conn=sqlite3.connect(tmp_path/'reviews.db')
        conn.row_factory=sqlite3.Row
        return conn
    def initial(_,key):
        assert key=='review'
        return profile,'2026-06',basis[0],parts,snap,None,True,{}
    api=FastAPI()
    api.include_router(evidence_routes(connect,initial,lambda *_:{
        '2026-05':{'input_rows':3,'cancelled_rows':1,'duplicate_valid_rows':0,
                   'orders':{'numerator':1,'denominator':2}}
    }))
    c=TestClient(api)
    path='/review/order-evidence'
    params={'basis':basis[0],'month':'2026-06','store':store_id('two')}
    assert c.get(path,params=params).json()['details']=='not_authorized'
    assert c.post(path+'/details',json=params).status_code==403
    assert c.get(path,params={**params,'month':'2026-05','store':''}).json()['details']=='historical_unavailable'
    assert c.post(path+'/details',json={**params,'month':'2026-05'}).status_code==410
    access=tmp_path/'data'/'table_access.json'
    grant={'dataset':snap.dataset,'version':snap.version,'month':'2026-06','scope':[params['store']],
           'row_filters':parts['data']['row_filters'],'expires_at':(datetime.now(timezone.utc)+timedelta(minutes=1)).isoformat()}
    access.write_text(json.dumps({profile.name:{'archive_order_evidence':grant}}))
    detail=c.post(path+'/details',json={**params,'scope':'all','search':'private-code-b'})
    assert detail.status_code==200, detail.text
    assert detail.json()['total']==1 and detail.json()['rows'][0]['store']=='two'
    assert detail.headers['cache-control']=='no-store'
    assert 'private-code-b' not in caplog.text
    assert c.post(path+'/details',json={**params,'store':''}).status_code==403
    ref=c.post(path+'/chat-reference',json={**params,'conversation':'SAME'})
    token=ref.json()['token']
    exact=order_evidence_reference.resolve(token,profile.name,'SAME')
    assert exact['scope']=='two' and exact['valid']==1 and 'private-code' not in str(exact)
    with pytest.raises(Exception,match='未发送'):
        order_evidence_reference.resolve(token,profile.name,'OTHER')
    raw_snapshot=snap.path.read_bytes()
    snap.path.write_bytes(b'synthetic incomplete DuckDB snapshot')
    try:
        failed=c.post(path+'/details',json={**params,'scope':'all'})
        assert failed.status_code==503 and 'private-code' not in failed.text and str(snap.path) not in failed.text
        basis[0]='f'*64
        failed=c.get(path,params={**params,'basis':basis[0]})
        assert failed.status_code==503 and str(snap.path) not in failed.text
        basis[0]='a'*64
    finally:
        snap.path.write_bytes(raw_snapshot)
    access.unlink()
    assert c.post(path+'/details',json={**params,'verify_only':True}).status_code==403
    assert c.get(path,params=params).json()['point']['valid']==1
    basis[0]='b'*64
    with pytest.raises(Exception,match='未发送'):
        order_evidence_reference.resolve(token,profile.name,'SAME')


def test_opted_in_same_name_uses_codes_and_exact_nonlegacy_grants(tmp_path, caplog):
    from terminator.report_evidence import coded_store_id

    profile, parts, before = fixture(tmp_path, [('prior','ok','yes','滨江店')])
    code = 'store_code'
    fields = {**before.schema, code:'keyword'}
    parts['data']['field_types'] = fields
    rows = [
        ('A-one','ok','yes','滨江店','A001'), ('A-two','ok','no','滨江店','A001'),
        ('B-one','ok','no','滨江店','B002'), ('B-two','ok','no','滨江店','B002'),
        ('c','ok','no','无码',''), ('d','ok','no','甲店','X3'),
        ('e','ok','no','乙店','X3'),  # code ambiguously owned by two labels
        ('repeat','ok','no','此店','X4'), ('repeat','ok','no','此店','X5'),
    ]
    iterable=[dict(zip(fields, (i,status,flag,'2026-06-17',store,key))) for i,status,flag,store,key in rows]
    dataset.publish_rows(profile,parts['data'],fields,lambda:(len(iterable),iter(iterable)),replace=True)
    snapshot=dataset.current(profile,parts['data'])
    evidence = tmp_path/'data'
    registry = evidence/'business_rule_shop_keys.json'
    policy=evidence/'table_access.json'
    basis=['a'*64]
    def connect():
        conn=sqlite3.connect(tmp_path/'review.db')
        conn.row_factory=sqlite3.Row
        return conn
    api=FastAPI()
    api.include_router(evidence_routes(connect,lambda *_:(profile,'2026-06',basis[0],parts,snapshot,None,True,{}),lambda *_:{}))
    c=TestClient(api)
    root='/review/order-evidence'
    q={'basis':basis[0],'month':'2026-06'}
    old=store_id('滨江店')
    a,b=coded_store_id(code,'A001'),coded_store_id(code,'B002')
    def allow(ids,version=snapshot.version):
        policy.write_text(json.dumps({profile.name:{'archive_order_evidence':{
            'dataset':snapshot.dataset,'version':version,'month':q['month'],'scope':ids,
            'row_filters':parts['data']['row_filters'],'expires_at':(datetime.now(timezone.utc)+timedelta(minutes=1)).isoformat(),
        }}}))
    allow([old])
    legacy=c.get(root,params={**q,'store':old}).json()
    assert legacy['point']['valid']==4 and legacy['details']=='available'
    registry.write_text(json.dumps({profile.name:[code]}))
    view=c.get(root,params=q).json()
    assert view['point']['valid']==8
    assert {(p['store'],p['label']) for p in view['choices'] if p['store']}=={
        (a,'滨江店 · 门店码 A001'), (b,'滨江店 · 门店码 B002')}
    assert c.get(root,params={**q,'store':a}).json()['rate']=='50.00'
    assert c.get(root,params={**q,'store':b}).json()['rate']=='0.00'
    assert c.get(root,params={**q,'store':old}).json()['point'] is None
    assert c.post(root+'/details',json={**q,'store':old}).status_code==409
    assert c.post(root+'/details',json={**q,'store':a}).status_code==403
    allow([a],before.version)
    assert c.post(root+'/details',json={**q,'store':a}).status_code==403
    allow([a])
    scoped=c.post(root+'/details',json={**q,'store':a,'scope':'all'})
    assert scoped.status_code==200, scoped.text
    assert {r['order'] for r in scoped.json()['rows']}=={'A-one','A-two'}
    assert c.post(root+'/details',json={**q,'store':b}).status_code==403
    assert c.post(root+'/details',json={**q,'store':''}).status_code==403
    assert c.post(root+'/details',json={**q,'store':a,'month':'2026-05'}).status_code==410
    assert c.post(root+'/details',json={**q,'store':a,'basis':'b'*64}).status_code==409
    assert 'A-one' not in caplog.text and 'B-one' not in caplog.text
    token=c.post(root+'/chat-reference',json={**q,'store':a,'conversation':'CODE'}).json()['token']
    assert order_evidence_reference.resolve(token,profile.name,'CODE')['valid']==2
    registry.unlink()
    with pytest.raises(Exception,match='未发送'):
        order_evidence_reference.resolve(token,profile.name,'CODE')
    registry.write_text(json.dumps({profile.name:[code]}))
    policy.unlink()
    assert c.post(root+'/details',json={**q,'store':a,'verify_only':True}).status_code==403
    assert c.get(root,params={**q,'store':a}).json()['point']['valid']==2
