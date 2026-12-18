import json
from contextlib import closing
from types import SimpleNamespace

from terminator.business_rule_audit import (
    bind_source, capture, chat_marker, note_use, original_source, public_decision, trusted_actor, used_reports, recorded_usage_for,
)
from terminator.business_rules import Contract, Decision, Mutation, RuleStore
from terminator.chat_history import append_user


CONTRACT = Contract(metric="shops", shop="store", orders="count", min_days="low", max_days="high")


def principal(identity, label="Same name", *, authenticated=True):
    return SimpleNamespace(scope={"user": SimpleNamespace(is_authenticated=authenticated, identity=identity, display_name=label)})


def test_private_link_requires_current_trusted_same_actor_and_exact_untampered_message(tmp_path, monkeypatch):
    import terminator.chat_history as history

    monkeypatch.setattr(history, "CHAT_DIR", tmp_path)
    source = "按规则使用这句话"
    marker = "a" * 32
    author, other = principal("id-one"), principal("id-two")
    observed = chat_marker(marker, author, eligible=True)
    assert observed["marker"] != marker
    append_user("demo", source, scope="actual", turn="turn-one", _ruleSource=observed)
    ref = bind_source("actual", "demo", marker, trusted_actor(author))
    assert ref and ref["digest"] != source and ref["actor"] == "id-one"
    assert bind_source("other", "demo", marker, trusted_actor(author)) is None
    assert bind_source("actual", "demo", marker, trusted_actor(other)) is None
    assert bind_source("actual", "demo", marker, None) is None
    assert original_source(ref, trusted_actor(other)) == {"status": "restricted"}
    assert original_source(ref, trusted_actor(principal("id-one", authenticated=False))) == {"status": "restricted"}
    assert original_source(ref, trusted_actor(author))["text"] == source
    assert original_source(ref, trusted_actor(author), read=lambda _c: []) == {"status": "unavailable"}
    assert original_source(ref, trusted_actor(author), read=lambda _c: [
        {"role": "user", "scope": "actual", "turn": "turn-one", "_ruleSource": observed, "text": "改过"}
    ]) == {"status": "unavailable"}
    append_user("demo", source, scope="actual", turn="different", _ruleSource=observed)
    assert bind_source("actual", "demo", marker, trusted_actor(author)) is None


def test_confirmation_keeps_original_version_actor_on_replay_and_hides_source_tokens(tmp_path):
    store = RuleStore(tmp_path/"rules.sqlite3")
    actor = {"id": "confirm:other", "label": "合成确认人"}
    ref = {"conversation": "private", "profile": "p", "turn": "secret-turn", "digest": "digest", "actor": "author"}
    mutation = Mutation(action="apply", reason="人为采用理由", decision=Decision(scope="profile", threshold=30, targets=["p"]))
    token = store.preview("p", "scope", CONTRACT, "ranking", "2026-05", "comparable", 0, mutation, source=ref)
    state = store.confirm("p", token, lambda *_: "comparable", actor=actor)
    assert store.confirm("p", token, lambda *_: "not repeated", actor={"id": "later","label": "后来点击者"}) == state
    with closing(store.connect()) as db:
        evidence = store.evidence(db, state.version)
    view = public_decision(state, evidence, viewer="p")
    assert view["confirmationId"] and view["reason"] == "人为采用理由" and view["confirmedBy"] == "合成确认人"
    assert view["sourceState"] == "restricted"
    shared = public_decision(state, evidence, viewer="p-share")
    assert shared["shared"] and shared["sourceState"] == "shared"
    assert shared["threshold"] == 30 and shared["version"] == state.version
    assert not (shared["reason"] or shared["confirmedBy"] or shared["confirmationId"] or shared["confirmPeriod"] or shared["confirmedAt"])
    assert all(key not in json.dumps(view,ensure_ascii=False) for key in ("private","secret-turn","digest","confirm:other","author"))


def test_capture_deduplicates_rendered_items_and_history_never_guesses_unrecorded_versions(tmp_path):
    actual = []
    metadata = {"period":"2026-06","rule_version":14}
    note_use(metadata,kind="ranking",location="榜单")
    with capture(actual, "html"):
        for _ in range(2):
            note_use(metadata,kind="ranking",location="榜单")
        note_use({"rule_version":"9"},kind="ranking",location="wrong")
    assert len(actual)==1 and actual[0]["output"]=="html"

    def report(folder, owner, mock, records):
        path=tmp_path/folder
        (path/"html").mkdir(parents=True)
        (path/"html"/"a.html").write_text("历史成品里有相同规则 v14 字样",encoding="utf-8")
        (path/"manifest.json").write_text(json.dumps({
            "profile":owner,"mock":mock,"files":{"main":"html/a.html","invalid":"html/../../../tmp/secret"},
            "business_rule_usage":records,
        },ensure_ascii=False))

    report("report_a","p",False,actual)
    report("report_b","another",False,actual)
    report("report_c","p",True,actual)
    report("report_d","p",False,[])
    [actual_report]=used_reports(tmp_path,"p",14)
    assert actual_report["name"]=="report_a"
    assert actual_report["files"]==[{"rel":"html/a.html","name":"a.html"}]
    assert not used_reports(tmp_path,"p",30)
    for i in range(27):
        report(f"report_z{i:02}", "p", False, actual)
    assert len(used_reports(tmp_path, "p", 14)) == 25
    assert all(report["name"] != "report_a" for report in used_reports(tmp_path, "p", 14))
    assert recorded_usage_for(tmp_path / "report_a") == actual
    assert recorded_usage_for(tmp_path / "report_d") == []
    assert recorded_usage_for(tmp_path / "report_c") is None
    assert recorded_usage_for(tmp_path / "old-archive-without-manifest") is None
