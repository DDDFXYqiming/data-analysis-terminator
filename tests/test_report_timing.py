
from terminator.report_history import manifest_path, write_manifest
from terminator.report_timing import measured_durations, service_origin, timing_sample, timing_scope, useful_timing_range


def test_scope_preserves_configuration_and_range_without_url_credentials():
    stamp = {"data": ("data.yaml", 123, 8, "digest"), "dataset": ("ds", 2, 3, "version2")}
    origin = service_origin("https://local:secret@localhost:8443/v1?token=secret")
    assert origin == ("https", "localhost", 8443)
    base = timing_scope("fixture", stamp, None, None, (origin, "model-a"))
    same_bytes = {**stamp, "data": ("data.yaml", 222, 8, "digest")}
    assert base == timing_scope("fixture", same_bytes, None, None, (origin, "model-a"))
    for new in (
        timing_scope("different-profile", stamp, None, None, (origin, "model-a")),
        timing_scope("fixture", stamp, "2026-01-01", "2026-01-31", (origin, "model-a")),
        timing_scope("fixture", {**stamp, "dataset": ("ds", 3, 4, "version3")}, None, None, (origin, "model-a")),
        timing_scope("fixture", stamp, None, None, (origin, "model-b")),
    ):
        assert new != base


def test_durable_and_live_durations_deduplicate_and_ignore_unproven_runs(tmp_path):
    scope = "a" * 64

    def report(seq, duration, finished, **overrides):
        root = tmp_path / f"report_{seq}"
        file = root / "html" / "report.html"
        file.parent.mkdir(parents=True)
        file.write_text("synthetic HTML", encoding="utf8")
        data = {"job_id": f"{seq:012x}", "mock": False, "timing": timing_sample(scope, finished, duration)}
        data.update(overrides)
        write_manifest(root, profile=data.pop("profile", "p"), outputs={"html":file}, extra=data)
        return file

    originals = [report(i, i + 100, i + 1000) for i in range(1, 7)]
    report(10, 400, 2000, mock=True)
    report(11, 400, 2000, profile="another")
    report(12, 400, 2000, timing=timing_sample("b" * 64, 2000, 400))
    report(13, 400, 2000, timing=None)
    report(14, 400, 2000).unlink()
    corrupt = report(15, 400, 2000)
    manifest_path(corrupt.parents[1]).write_text("{", encoding="utf8")
    diverted = report(16, 400, 2000)
    write_manifest(diverted.parents[1], profile="p", outputs={"html":diverted},
        extra={"mock":False,"job_id":"f"*12,"timing":timing_sample(scope,2000,400)})
    diverted.unlink()
    diverted.symlink_to(originals[0])
    # One finished in this process even though writing its manifest failed.
    live_file = report(17, 210, 2000)
    manifest_path(live_file.parents[1]).unlink()
    live = [
        {"id":"000000000006","profile":"p","status":"done","mock":False,
         "timing":timing_sample(scope,1006,106),"outputs":[{"path":str(originals[-1])}]},
        {"id":"000000000011","profile":"p","status":"done","mock":False,
         "timing":timing_sample(scope,2000,210),"outputs":[{"path":str(live_file)}]},
        {"id":"a"*12,"profile":"p","status":"error","mock":False,
         "timing":timing_sample(scope,2100,300),"outputs":[{"path":str(live_file)}]},
    ]
    assert measured_durations(tmp_path,"p",scope,[]) == [106,105,104,103,102]
    assert measured_durations(tmp_path,"p",scope,live) == [210,106,105,104,103]
    assert measured_durations(tmp_path,"not p",scope,[]) == []


def test_useful_timing_range_comes_from_distinct_measured_samples():
    assert useful_timing_range([]) is None
    assert useful_timing_range([900.4]) is None
    assert useful_timing_range([900.41, 900.45]) is None
    assert useful_timing_range([0.5, 0.61]) is None
    assert useful_timing_range([2.0, 5.25]) == (2, 6)
    assert useful_timing_range([721.1, 900.34, 1079.3]) == (720, 1080)
