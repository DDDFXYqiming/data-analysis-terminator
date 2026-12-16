from .test_batch_delivery_417_424 import fixture, review

BASE="/api/batch-reports/shop"


def test_history_keeps_old_rule_and_rechecks_current_authorization(tmp_path,monkeypatch):
    client,cfg,publish,out,rows=fixture(tmp_path,monkeypatch)
    publish([dict(r,order=k) for r,k in zip(rows,[20,40,60,99],strict=True)],1)
    terms=[{"field":"order","op":"gte","value":30}]
    cfg["metrics"]["metrics"][1]["filters"]=terms
    for role in cfg["data"]["batch_delivery"]["roles"]:
        for block in role["blocks"]: block["allow_empty"]=True
    def run():
        v=review(client).json()
        r=client.post(BASE+"/confirm",json={"token":v["token"]})
        assert r.is_success,r.text
        return r.json()
    first=run()
    old=BASE+"/history/"+first["batch"]
    store=next(f for f in first["files"] if f["entryId"]=="store--a")
    old_url=BASE+"/"+first["batch"]+"/files/"+store["name"]
    source=client.get(old_url).content
    terms[0]["value"]=14
    second=run()
    assert second["batch"]!=first["batch"]
    hist=client.get(BASE+"/history",params={"organization":"w","limit":1}).json()
    assert hist["more"] and hist["items"][0]["batch"]==second["batch"]
    assert client.get(BASE+"/history",params={"period":"never"}).json()["items"]==[]
    assert client.get(BASE+"/history",params={"offset":1,"limit":1}).json()["items"][0]["batch"]==first["batch"]
    a=client.get(old).json()
    b=client.get(BASE+"/history/"+second["batch"]).json()
    assert (a["basis"]["detail"][0]["value"],b["basis"]["detail"][0]["value"])==(30,14)
    assert a["selection"]["scope"]==["hq"] and client.get(old_url).content==source
    (out/"shop"/first["batch"]/store["name"]).unlink()
    after=client.get(old).json()
    assert next(r for r in after["entries"] if r["id"]=="store--a")["status"]=="missing"
    assert client.get(old_url).status_code==404
    cfg["data"]["batch_delivery"]["allowed"]=["e","c"]
    limited=client.get(old).json()
    assert limited["limited"] and limited["selection"] is None and limited["basis"]=={}
    assert {r["objectId"] for r in limited["entries"]}=={"e","c"}
    assert client.get(old_url).status_code==409
    assert client.get(BASE+"/history",params={"organization":"w"}).status_code==404
