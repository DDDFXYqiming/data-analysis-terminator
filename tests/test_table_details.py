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
    monkeypatch.setattr("terminator.api.table_details.read_profile", lambda _: cfg)
    with pytest.raises(HTTPException) as hidden:
        service.fetch(DetailRequest(ticket=entry["ticket"], index=1))
    assert hidden.value.status_code == 403
    policy.write_text("{}", encoding="utf8")
    with pytest.raises(HTTPException) as revoked:
        service.fetch(DetailRequest(ticket=entry["ticket"], index=0))
    assert revoked.value.status_code == 403
