from contextlib import contextmanager

from .test_batch_delivery_417_424 import fixture, review
from terminator.api import batch_delivery as delivery


def test_preview_uses_ephemeral_object_partition_and_no_raw_rows(tmp_path,monkeypatch):
    api,cfg,publish,_,records=fixture(tmp_path,monkeypatch)
    main=[dict(records[0],order=n,amount=1) for n in range(270)]
    other=[dict(records[-1],order=998,amount=900)]
    publish(main+other,1)
    roles=cfg["data"]["batch_delivery"]["roles"]
    for role in roles:
        if role["id"] in {"store","ledger"}:
            role["blocks"][0]["detail"]=True
    actual=delivery._authorized_db
    copies=[]
    @contextmanager
    def count(snapshot,plan,visible):
        with actual(snapshot,plan,visible) as locked:
            assert locked.path.is_file()
            copies.append(locked.path)
            yield locked
    monkeypatch.setattr(delivery,"_authorized_db",count)
    west=review(api,roles=["store","ledger"],scope=["a"]).json()
    assert west["count"]==1 and west["entries"][0]["rows"]==270
    rows=west["entries"][0]["blocks"][0]
    assert rows["rowCount"]==270 and len(rows["rows"])==16
    assert "rawRows" not in rows and len(copies)==1 and not copies[0].exists()
    no=review(api,roles=["store"],scope=["c"]).json()
    assert "没有获准的真实数据" in " ".join(no["entries"][0]["problems"])
    assert review(api,roles=["store"],scope=["guarded"]).status_code==400
