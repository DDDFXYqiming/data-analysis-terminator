from io import BytesIO
from urllib.parse import quote

from openpyxl import load_workbook

from .test_batch_delivery_417_424 import fixture,review

BASE="/api/batch-reports/shop"


def install_reference(cfg,publish,rows):
    data=cfg["data"]
    data.update(month_field="month",target_month="202601")
    data["field_types"].update(month="keyword",pct="float")
    actual=[]
    for index,row in enumerate(rows[:3]):
        actual.extend(dict(row,order=1000*index+i,month="202601",pct=3.50 if row["region"]=="E" else 1.0) for i in range(30))
    publish(actual,1)
    data["batch_delivery"]["references"]=[dict(id="approved",metric="rate",period="202601",version=2,
        field="pct",month_field="month",value=2.31,precision=2,outside_samples={"e":[30,30]})]
    data["batch_delivery"]["roles"][1]["blocks"].append({"id":"region_rate","metric":"rate","type":"summary"})
    data["batch_delivery"]["roles"][1]["formats"]=["html","xlsx"]
    cfg["metrics"]["metrics"].append({"id":"rate","module":"aggregate",
        "measures":[{"key":"ratio","field":"pct","op":"avg","unit":"%","precision":2}]})


def test_reference_is_not_used_without_an_explicit_request(tmp_path,monkeypatch):
    client,cfg,publish,out,rows=fixture(tmp_path,monkeypatch)
    install_reference(cfg,publish,rows)
    assert client.get(BASE).is_success
    off=review(client,scope=["e"],roles=["region"]).json()
    assert off["entries"][0]["rows"]==30 and "comparison" not in off["entries"][0]
    opt=review(client,scope=["e","w"],roles=["region"],references={"region":"approved"}).json()
    east=next(e for e in opt["entries"] if e["objectId"]=="e")
    west=next(e for e in opt["entries"] if e["objectId"]=="w")
    assert east["comparison"]=={"company":"2.31%","local":"3.50%","period":"202601"}
    assert "referenceGrant" not in east and "outside_samples" not in repr(opt)
    assert "未获准" in west["comparisonNote"] and "comparison" not in west
    view=f"{BASE}/preview/{opt['token']}/region--e/html"
    content=client.get(view)
    assert content.is_success and "总部参考值" in content.text and "2.31%" in content.text
    assert "referenceGrant" not in content.text and "<a " not in content.text
    r=client.post(BASE+"/confirm",json={"token":opt["token"]})
    assert r.is_success,r.text
    formal=r.json()
    files=[x for x in formal["files"] if x["objectId"]=="e"]
    def path(f):
        return f"{BASE}/{formal['batch']}/files/{quote(f['name'],safe='')}"
    xl=client.get(path(next(f for f in files if f["format"]=="xlsx")))
    w=load_workbook(BytesIO(xl.content),data_only=True)
    assert w["授权对标"]["B2"].value==.0231 and w["授权对标"]["B2"].number_format=="0.00%"
    html=next(f for f in files if f["format"]=="html")
    data=cfg["data"]
    data["batch_delivery"]["references"][0]["outside_samples"]={"e":[5,30]}
    assert client.get(path(html)).status_code==409
    fallback=review(client,scope=["e"],roles=["region"],references={"region":"approved"}).json()
    assert fallback["token"] and "最小样本" in fallback["entries"][0]["comparisonNote"]
    assert "comparison" not in fallback["entries"][0]
    safe=client.get(f"{BASE}/preview/{fallback['token']}/region--e/html").text
    assert "3.50%" in safe and "2.31%" not in safe


def test_reference_invalidates_when_month_changes_or_choices_narrow(tmp_path,monkeypatch):
    client,cfg,publish,_,rows=fixture(tmp_path,monkeypatch)
    install_reference(cfg,publish,rows)
    picks={"scope":["e"],"roles":["region"],"references":{"region":"approved"}}
    reviewed=review(client,**picks).json()
    r=client.post(BASE+"/confirm",json={"token":reviewed["token"]})
    assert r.is_success,r.text
    manifest=r.json()
    url=f"{BASE}/{manifest['batch']}/files/{quote(manifest['files'][0]['name'],safe='')}"
    cfg["data"]["target_month"]="202602"
    assert client.get(url).status_code==409
    cfg["data"]["target_month"]="202601"
    cfg["metrics"]["metrics"][-1]["filters"]=[{"field":"order","op":"gte","value":2000}]
    opted=review(client,**picks).json()
    assert "口径" in opted["entries"][0]["comparisonNote"] and "comparison" not in opted["entries"][0]
    assert client.get(url).status_code==409


def test_conflicting_publications_do_not_disable_local_report(tmp_path,monkeypatch):
    client,cfg,publish,_,rows=fixture(tmp_path,monkeypatch)
    install_reference(cfg,publish,rows)
    registered=cfg['data']['batch_delivery']['references']
    registered.append({**registered[0],'id':'alternate','value':9.11})
    assert next(r for r in client.get(BASE).json()['roles'] if r['id']=='region')['references']==[]
    independent=review(client,scope=['e'],roles=['region'],references={'region':'approved'}).json()
    assert independent['token'] and 'comparison' not in independent['entries'][0]
