"""Private snapshot lifecycle and service-policy binding without new user identities."""
from contextlib import closing
from datetime import datetime, timedelta, timezone
from pathlib import Path
import json
import time

from terminator.report_es_archive import Capture, Grant, grants_for, open_store, prune


def policy():
    return dict(index="order-history", index_uuid="a"*22, metric="orders", month="2026-06",
                order_field="order_id", date_field="order_day", store_field="shop_code",
                status_field="status", flag_field="complaint", cancelled="cancelled", complaint="yes",
                row_filters=[dict(field="region",op="eq",value="north")],
                max_rows=2000, retention_hours=2,
                expires_at=(datetime.now(timezone.utc)+timedelta(days=1)).isoformat())


def test_admin_policy_is_exact_default_off_and_no_client_identity(tmp_path):
    profile = tmp_path/"profiles"/"sales"
    profile.mkdir(parents=True)
    data = tmp_path/"data"
    data.mkdir()
    assert grants_for(profile)==()
    assert Capture.prepare(profile,data,{},None,None) is None
    assert list(data.iterdir())==[]
    grant=policy()
    rules=data/"table_access.json"
    rules.write_text(json.dumps({profile.name:{"es_archived_order_evidence":grant}}))
    good,=grants_for(profile)
    assert good.fields==("order_id","order_day","shop_code","status","complaint")
    for change in (dict(max_rows=20001),dict(retention_hours=721),dict(store_field="order_id"),
                   dict(expires_at="2027-01-01T12:00:00"),dict(access="viewer-self-declared"),
                   dict(order_field="secret*")):
        rules.write_text(json.dumps({profile.name:{"es_archived_order_evidence":{**grant,**change}}}))
        assert grants_for(profile)==()
    assert not (data/"private-es-order-evidence").exists()


def test_sparse_private_receipt_expires_without_erasing_recent_versions(tmp_path):
    now=time.time()
    with closing(open_store(tmp_path,create=True)) as db, db:
        for job,expire in (("a"*12,now-1),("b"*12,now+10),("c"*12,now-91*86400)):
            db.execute("INSERT INTO receipts VALUES (?,?,?,?,?)",(job,expire,"meta","private-projection",18))
        prune(db,now=now)
        result=db.execute("SELECT job,rows,bytes FROM receipts ORDER BY job").fetchall()
    assert result==[("a"*12,None,0),("b"*12,"private-projection",18)]
    assert list(tmp_path.iterdir())==[Path(tmp_path/"private-es-order-evidence")]
