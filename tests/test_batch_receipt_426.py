
from .test_batch_delivery_417_424 import fixture, review
from terminator.api import batch_delivery as delivery


def path(name, manifest):
    from urllib.parse import quote
    return f"/api/batch-reports/shop/{manifest['batch']}/files/{quote(name,safe='')}"


def test_locked_rule_change_applies_to_next_batch_only_with_same_access(tmp_path,monkeypatch):
    original=delivery._render_html
    switched=False
    def while_render(entry,period,version,file):
        nonlocal switched
        if not switched:
            switched=True
            m["filters"][0]["value"]=14
        return original(entry,period,version,file)
    monkeypatch.setattr(delivery,"_render_html",while_render)
    api,cfg,publish,_,records=fixture(tmp_path,monkeypatch)
    publish([dict(r,order=k) for r,k in zip(records,[10,20,40,300],strict=True)],1)
    m=cfg["metrics"]["metrics"][0]
    m["filters"]=[dict(field="order",op="gte",value=30)]
    old=review(api,roles=["brief"]).json()
    r=api.post("/api/batch-reports/shop/confirm",json={"token":old["token"]})
    assert r.is_success,r.text
    first=r.json()
    first_name=first["files"][0]["name"]
    earlier=api.get(path(first_name,first))
    assert "<td>1</td>" in earlier.text and first["basis"]["n"][0]["value"]==30
    second=review(api,roles=["brief"]).json()
    q=api.post("/api/batch-reports/shop/confirm",json={"token":second["token"]}).json()
    assert q["basis"]["n"][0]["value"]==14 and first["batch"]!=q["batch"]
    assert "<td>2</td>" in api.get(path(q["files"][0]["name"],q)).text
    assert api.get(path(first_name,first)).content==earlier.content


def test_revoked_scope_during_render_removes_only_affected_entries(tmp_path,monkeypatch):
    original=delivery._render_html
    changed=False
    def change(entry,period,version,file):
        nonlocal changed
        if not changed:
            changed=True
            cfg["data"]["batch_delivery"]["allowed"].remove("a")
        return original(entry,period,version,file)
    monkeypatch.setattr(delivery,"_render_html",change)
    api,cfg,_,out,_=fixture(tmp_path,monkeypatch)
    old=review(api,roles=["region","store"]).json()
    r=api.post("/api/batch-reports/shop/confirm",json={"token":old["token"]})
    assert r.is_success,r.text
    m=r.json()
    states={v["id"]:v["status"] for v in m["entries"]}
    assert states["region--w"]==states["store--a"]=="revoked"
    assert states["region--e"]==states["store--b"]==states["store--c"]=="done"
    assert {f["objectId"] for f in m["files"]}=={"e","b","c"}
    assert len(list((out/"shop"/m["batch"]).glob("*.html")))==3
