import json

import pytest
from fastapi import HTTPException

from terminator.api.table_details import DetailRequest, TableDetails


def test_detail_grants_are_scoped_to_visible_rows_and_rechecked(tmp_path, monkeypatch):
    profile = tmp_path / "profiles" / "orders"
    profile.mkdir(parents=True)
    policy = tmp_path / "data" / "table_access.json"
    policy.parent.mkdir()
    metric = dict(id="sales", module="aggregate", dimensions=[dict(key="shop", field="store")],
                  measures=[dict(key="amount", field="amount", op="sum")])
    source = dict(dataset_id="test", field_types=dict(store="string", amount="number", private="string"))
    cfg = dict(data=source, metrics=dict(metrics=[metric]))
    block = dict(metric="sales", limit=1, detail_fields=["amount"])
    result = dict(engine="duckdb", datasetId="test", version=1, items=[dict(shop="A"), dict(shop="B")])
    service = TableDetails(lambda _: "v1")
    assert service.describe(profile, cfg, block, result, "v1") is None
    grant = dict(dataset="test", keys=dict(shop="store"), fields=dict(amount="金额"))
    policy.write_text(json.dumps(dict(orders=dict(sales=grant))), encoding="utf8")
    assert "ticket" not in service.describe(profile, cfg, dict(block, detail_fields=["private"]), result, "v1")
    assert "ticket" not in service.describe(profile, cfg, dict(block, row_filter={}), result, "v1")
    entry = service.describe(profile, cfg, block, result, "v1")
    ordered = service.describe(profile, cfg, dict(block, table_order=dict(key="shop", direction="desc")), result, "v1")
    assert set(service.entries[ordered["ticket"]].keys) == {1}
    unlimited = service.describe(profile, cfg, dict(block, limit_unbounded=True), result, "v1")
    assert set(service.entries[unlimited["ticket"]].keys) == {0, 1}
    monkeypatch.setattr("terminator.api.table_details.read_profile", lambda _: cfg)
    with pytest.raises(HTTPException) as hidden:
        service.fetch(DetailRequest(ticket=entry["ticket"], index=1))
    assert hidden.value.status_code == 403
    policy.write_text("{}", encoding="utf8")
    with pytest.raises(HTTPException) as revoked:
        service.fetch(DetailRequest(ticket=entry["ticket"], index=0))
    assert revoked.value.status_code == 403


def test_detail_failures_keep_the_grant_and_retained_version_bound_separately(tmp_path, monkeypatch):
    from terminator.data import dataset

    profile = tmp_path / "profiles" / "orders"
    profile.mkdir(parents=True)
    ds_id = "ds_" + "a" * 32
    fields = dict(shop="keyword", order_id="keyword", amount="integer")
    source = dict(engine="duckdb", dataset_id=ds_id, field_types=fields)
    metric = dict(id="sales", module="aggregate", dimensions=[dict(key="shop", field="shop")],
                  measures=[dict(key="amount", field="amount", op="sum")])
    cfg = dict(data=source, metrics=dict(metrics=[metric]))
    monkeypatch.setattr("terminator.api.table_details.read_profile", lambda _: cfg)
    rows = [dict(shop="A", order_id="synthetic-A", amount=10)]
    dataset.publish_rows(profile, source, fields, lambda: (len(rows), iter(rows)), replace=True)
    version = dataset.current(profile, source)
    policy = tmp_path / "data" / "table_access.json"
    grant = json.dumps(dict(orders=dict(sales=dict(
        dataset=ds_id, keys=dict(shop="shop"), fields=dict(order_id="订单号")))))
    policy.write_text(grant, encoding="utf8")
    service = TableDetails(lambda _: "fixed-test-config")
    result = dict(engine="duckdb", datasetId=ds_id, version=version.version, items=[dict(shop="A")])
    ticket = service.describe(profile, cfg, dict(metric="sales", detail_fields=["order_id"]), result, "fixed-test-config")["ticket"]
    req = DetailRequest(ticket=ticket, index=0)
    assert service.fetch(req)["rows"] == [["synthetic-A"]]
    held = version.path.with_suffix(".held")
    version.path.rename(held)
    with pytest.raises(HTTPException) as missing:
        service.fetch(req.model_copy(update={"verifyOnly": True}))
    assert missing.value.status_code == 410 and missing.value.detail["code"] == "detail_version_unavailable"
    assert missing.value.headers["Cache-Control"] == "no-store"
    assert "synthetic-A" not in str(missing.value.detail) and str(version.path) not in str(missing.value.detail)

    # Revoke the grant while the version is still missing: its availability is no longer visible.
    policy.write_text("{}", encoding="utf8")
    with pytest.raises(HTTPException) as revoked:
        service.fetch(req)
    assert revoked.value.status_code == 403 and revoked.value.detail["code"] == "detail_not_allowed"
    policy.write_text(grant, encoding="utf8")
    held.rename(version.path)

    dataset.publish_rows(profile, source, fields, lambda: (len(rows), iter(rows)), replace=True)
    with pytest.raises(HTTPException) as changed:
        service.fetch(req)
    assert changed.value.status_code == 409 and changed.value.detail["code"] == "detail_version_changed"
