from hashlib import sha256
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from threading import Event, Thread
from time import monotonic, sleep
from urllib.parse import quote

from terminator.api import batch_summary
from terminator.config.settings import Settings

from .test_batch_delivery_417_424 import fixture, review

BASE="/api/batch-reports/shop"


def test_batch_summary_isolated_contract_and_retry(tmp_path,monkeypatch):
    requests=[]
    allow=Event()
    class FixtureModel(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass
        def do_POST(self):
            assert self.path=="/v1/chat/completions"
            incoming=json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            prompt=json.loads(incoming["messages"][-1]["content"])
            requests.append(prompt)
            first=prompt["evidence"][0]["value"]
            response={"evidence":["provided-elsewhere"],"needs_review":False} if (
                prompt["audience"]=="store" and first=="2" and not allow.is_set()
            ) else {"evidence":["F1"],"needs_review":False}
            payload=json.dumps({"choices":[{"message":{"content":json.dumps(response)}}]}).encode()
            self.send_response(200)
            self.send_header("Content-Type","application/json")
            self.end_headers()
            self.wfile.write(payload)
    with ThreadingHTTPServer(("127.0.0.1",0),FixtureModel) as http:
        thread=Thread(target=http.serve_forever,daemon=True)
        thread.start()
        try:
            monkeypatch.setattr(batch_summary,"get_settings",lambda:Settings(_env_file=None,
                LLM_BASE_URL=f"http://127.0.0.1:{http.server_port}/v1",LLM_MODEL="synthetic-fixture",
                LLM_API_KEY="synthetic-test-token",LLM_TIMEOUT_SECONDS=1))
            api,cfg,publish,output,rows=fixture(tmp_path,monkeypatch)
            d=cfg["data"]["batch_delivery"]
            d["roles"][0]["summary_evidence"]=["one"]
            store=next(r for r in d["roles"] if r["id"]=="store")
            store["blocks"].append({"id":"allowed_count","label":"本店获准单量","metric":"n","type":"summary"})
            store["summary_evidence"]=["allowed_count"]
            d["recipients"][5]["label"]="EAST_ONLY_OUTSIDE_LABEL"
            full=[]
            for idx,r in enumerate(rows[:3],1):
                full.extend(dict(r,order=idx*100+j) for j in range(idx))
            publish(full,1)
            data=review(api,roles=["brief","store"],summary_roles=["brief","store"]).json()
            assert data["token"] and data["entries"][0]["summaryPreview"]["ready"]
            assert requests==[] and "summaryPlan" not in repr(data)
            r=api.post(BASE+"/confirm",json={"token":data["token"],"background":True})
            assert r.is_success,r.text
            token=r.json()["batch"]
            folder=output/"shop"/token
            def wait():
                deadline=monotonic()+10
                while monotonic()<deadline:
                    j=api.get(f"{BASE}/{token}/progress").json()
                    if j["phase"]=="settled":
                        return j
                    sleep(.035)
                raise AssertionError(j)
            seen=wait()
            assert (seen["counts"]["done"],seen["counts"]["partial"])==(3,1)
            assert len(requests)==4 and "EAST_ONLY_OUTSIDE_LABEL" not in repr(requests)
            assert sorted(r["evidence"][0]["value"] for r in requests)==["1","2","3","6"]
            assert all(set(k["evidence"][0])=={"id","label","value"} for k in requests)
            assert len({r["run"] for r in requests})==len(requests)
            b=next(x for x in seen["entries"] if x["id"]=="store--b")
            assert b["formats"][-1]["reason"].startswith("模型未完成")
            before={f.name:(sha256(f.read_bytes()).hexdigest(),f.stat().st_mtime_ns)
                    for f in folder.glob("*.html")}
            allow.set()
            retry=api.post(f"{BASE}/{token}/retry",json={"entry":"store--b","format":"summary"})
            assert retry.is_success,retry.text
            assert wait()["counts"]["done"]==4 and len(requests)==5
            assert all((sha256((folder/n).read_bytes()).hexdigest(),(folder/n).stat().st_mtime_ns)==s
                       for n,s in before.items())
            hist=api.get(f"{BASE}/history/{token}").json()
            current=[f for f in hist["files"] if f["entryId"]=="store--b"]
            fname=next(f["name"] for f in current if f["format"]=="summary")
            def link(name): return f"{BASE}/{token}/files/{quote(name,safe='')}"
            html=api.get(link(fname)).text
            assert "本店获准单量" in html and "：2" in html and "本批依据 F1" in html
            store["summary_evidence"]=[]
            assert api.get(link(fname)).status_code==409
            assert api.get(link(next(f["name"] for f in current if f["format"]=="html"))).status_code==200
        finally:
            http.shutdown()
            thread.join(timeout=2)
