from fastapi import FastAPI
from fastapi.testclient import TestClient

from terminator.api.editor_recovery import recovery_router


def test_recovery_isolated_and_cannot_resurrect_discarded_edits(tmp_path):
    (tmp_path / "demo").mkdir()
    (tmp_path / "second").mkdir()
    app = FastAPI()
    app.include_router(recovery_router(tmp_path, tmp_path / "drafts.sqlite3", lambda _: "current"))
    url = "/api/editor-recovery/demo"
    client = TestClient(app)
    assert client.get(url).status_code == 422
    client.headers["X-Draft-Key"] = "a" * 64
    assert client.get(url).json() == {"token": "", "content": "", "revision": "current"}
    change = {"previous": "", "token": "a" * 32, "content": "revision one"}
    assert client.put(url, json=change).status_code == 200
    assert client.put(url, json=change).status_code == 200
    assert client.get(url).json()["content"] == "revision one"
    assert not client.get("/api/editor-recovery/second").json()["content"]
    assert not client.get(url, headers={"X-Draft-Key": "b" * 64}).json()["content"]
    assert client.put(url, json={**change, "content": "other"}).status_code == 409
    discard = {"previous": change["token"], "token": "b" * 32, "content": ""}
    assert client.put(url, json=discard).status_code == 200
    assert client.put(url, json=change).status_code == 409
    assert not client.get(url).json()["content"]
    assert not list((tmp_path / "demo").iterdir())
