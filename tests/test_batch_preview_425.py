from .test_batch_delivery_417_424 import fixture,review


def test_format_preview_never_publishes_and_does_not_consume_receipt(tmp_path,monkeypatch):
    api,_,_,out,_=fixture(tmp_path,monkeypatch)
    data=review(api,scope=["w"]).json()
    path=f"/api/batch-reports/shop/preview/{data['token']}"
    x=api.get(path+"/ledger--w/xlsx")
    assert x.is_success and b"Excel" in x.content and b"<td>1</td>" in x.content and b"<td>3</td>" not in x.content
    assert x.headers["cache-control"]=="no-store"
    assert "sandbox" in x.headers["content-security-policy"]
    assert api.get(path+"/region--e/html").status_code==404 and api.get(path+"/ledger--w/html").status_code==404
    assert not out.exists()
    artifact=api.post("/api/batch-reports/shop/confirm",json={"token":data["token"]})
    assert artifact.is_success
    assert api.get(path+"/ledger--w/xlsx").status_code==409


def test_rules_change_invalidates_the_old_read_only_preview(tmp_path,monkeypatch):
    api,cfg,_,out,_=fixture(tmp_path,monkeypatch)
    v=review(api,roles=["region"],scope=["w"]).json()
    url=f"/api/batch-reports/shop/preview/{v['token']}/region--w/html"
    assert api.get(url).is_success
    cfg["metrics"]["metrics"][1]["filters"]=[{"field":"amount","op":"gte","value":2}]
    r=api.get(url)
    assert r.status_code==409 and "重新核对" in r.json()["detail"] and not out.exists()
    fresh=review(api,roles=["region"],scope=["w"]).json()
    current=api.get(f"/api/batch-reports/shop/preview/{fresh['token']}/region--w/html")
    assert current.is_success and "<td>2</td>" in current.text and "<td>1</td>" not in current.text
