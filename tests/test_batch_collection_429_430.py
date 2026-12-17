from io import BytesIO
from zipfile import ZipFile

from openpyxl import load_workbook

from .test_batch_delivery_417_424 import fixture, review

BASE="/api/batch-reports/shop"


def test_reopen_exact_batch_and_package_only_authorized_files(tmp_path,monkeypatch):
    api,cfg,_,out,_=fixture(tmp_path,monkeypatch)
    view=review(api).json()
    r=api.post(BASE+"/confirm",json={"token":view["token"]})
    assert r.is_success,r.text
    m=r.json()
    path=f"{BASE}/{m['batch']}"
    actual=out/"shop"/m["batch"]
    ledger=next(f for f in m["files"] if f["entryId"]=="ledger--w")
    west=next(f for f in m["files"] if f["entryId"]=="store--a")
    xl=api.get(path+"/files/"+ledger["name"]+"?view=true")
    assert xl.is_success and "<td>1</td>" in xl.text and "<td>3</td>" not in xl.text
    assert "no-store" in xl.headers["cache-control"]
    html=api.get(path+"/files/"+west["name"]+"?view=true")
    assert html.is_success and "<td>1</td>" in html.text and "<td>3</td>" not in html.text
    current=api.get(path+"/package",params={"organization":"w"}).json()
    assert current["count"]==len(current["files"])==4,current
    pack=lambda plan:api.post(path+"/package",json={"organization":"w","token":plan["token"]})
    with ZipFile(BytesIO(pack(current).content)) as zf:
        assert sorted(zf.namelist())==sorted(current["files"])
        book=load_workbook(BytesIO(zf.read(ledger["name"])),data_only=True)
        assert any(1 in row for sheet in book for row in sheet.values)
    # A later batch has the same name. The old reference must not resolve to it.
    later=review(api).json()
    assert api.post(BASE+"/confirm",json={"token":later["token"]}).is_success
    removed=(actual/ledger["name"]).read_bytes()
    (actual/ledger["name"]).unlink()
    missing=api.get(path+"/files/"+ledger["name"]+"?view=true")
    assert missing.status_code==404 and "缺失" in missing.json()["detail"]
    assert pack(current).status_code==409
    partial=api.get(path+"/package",params={"organization":"w"}).json()
    assert len(partial["files"])==3 and partial["excluded"]==[{"id":"ledger--w","label":"w","format":"xlsx","reason":"正式文件已缺失"}]
    with ZipFile(BytesIO(pack(partial).content)) as zf:
        assert ledger["name"] not in zf.namelist()
        assert zf.read(west["name"])==(actual/west["name"]).read_bytes()
    (actual/ledger["name"]).write_bytes(removed)
    restored=api.get(path+"/package",params={"organization":"w"}).json()
    assert len(restored["files"])==4
    with ZipFile(BytesIO(pack(restored).content)) as zf:
        assert len(set(zf.namelist()))==4 and zf.read(ledger["name"])==removed
        assert zf.read(west["name"])==(actual/west["name"]).read_bytes()
    cfg["data"]["batch_delivery"]["allowed"]=["e","c"]
    assert api.get(path+"/files/"+west["name"]).status_code==409
    assert api.get(path+"/files/"+west["name"]+"?view=true").status_code==409
    assert pack(partial).status_code==404
    assert not list(out.rglob("*.zip"))
