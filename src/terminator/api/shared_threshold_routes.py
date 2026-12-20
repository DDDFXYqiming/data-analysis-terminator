"""Explicit shared rule review on the existing business-rule confirmation ledger."""
from __future__ import annotations

from contextlib import closing

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field

from terminator.business_rule_audit import public_decision, trusted_actor
from terminator.business_rules import (
    Mutation, RuleConflict, RuleError, RuleStore, fingerprint, observed_rules, period_of, proposed_state,
)
from terminator.config.profile import ProfileError, read_profile
from terminator.data import dataset
from terminator.logger import get_logger
from terminator.analysis.shared_thresholds import PURPOSE, evaluate, locations, plan, states_for, unbound_metrics

log = get_logger(__name__)


class SharedSelection(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    rule: str = Field(pattern=r"^[A-Za-z_][A-Za-z0-9_.-]{0,63}$")
    start: str | None = Field(default=None, pattern=r"^20\d\d-\d\d-\d\d$")
    end: str | None = Field(default=None, pattern=r"^20\d\d-\d\d-\d\d$")


class SharedPreview(SharedSelection):
    mutation: Mutation


class SharedConfirmation(SharedSelection):
    token: str = Field(pattern=r"^[A-Za-z0-9_-]{32}$")


def shared_threshold_routes(profile_path, store: RuleStore):
    router = APIRouter()

    def load(name, body):
        path = profile_path(name)
        try:
            cfg = read_profile(str(path))
            rules = plan(cfg)
            rule = rules.get(body.rule)
            if rule is None:
                raise RuleError("本方案没有这条已登记的共享阈值")
            snap = dataset.current(path, cfg["data"])
            period = period_of(cfg["data"], body.start, body.end)
            references = locations(cfg, {x.metric for x in rule.declaration.bindings})
            unbound = unbound_metrics(cfg, rule)
            basis = fingerprint((name, rule.signature, cfg["data"], cfg["metrics"], snap.info(),
                                 body.start, body.end, references, unbound))
        except (ProfileError, OSError, ValueError, RuntimeError) as exc:
            raise HTTPException(422, str(exc)) from exc
        return path, cfg, rules, rule, snap, period, basis, references, unbound

    @router.get("/{name}/shared/targets")
    def shared_targets(name: str):
        path = profile_path(name)
        try:
            from terminator.api.shared_binding_edit import catalog

            cfg = read_profile(str(path))
            rules = plan(cfg)
            candidates = catalog(cfg, rules)
        except (ProfileError, OSError, ValueError, RuntimeError) as exc:
            return {"rules": [], "reason": str(exc)}
        return {"rules": [r.declaration.model_dump() for r in rules.values()], "candidates": candidates,
                "reason": None if rules else "本方案尚未显式登记共享阈值与绑定"}

    @router.post("/{name}/shared/status")
    def shared_status(name: str, body: SharedSelection):
        path, _cfg, _rules, rule, snap, period, _basis, references, unbound = load(name, body)
        with closing(store.connect()) as db:
            states = states_for(rule, store.states(db, rule.signature, path.name))
            active = RuleStore.active(states, period)
            def present(state):
                return public_decision(state, store.evidence(db, state.version), viewer=path.name)
            return {"active": present(active) if active else None, "history": [present(x) for x in states],
                    "dataVersion": snap.info()["version"], "references": references, "unbound": unbound,
                    "period": period}

    @router.post("/{name}/shared/preview")
    def shared_preview(name: str, body: SharedPreview):
        path, cfg, rules, rule, snap, period, basis, references, unbound = load(name, body)
        with closing(store.connect()) as db:
            expected = store.version(db)
        states = observed_rules(path)
        try:
            candidate = proposed_state(path.name, rule.signature, rule.target, PURPOSE, period,
                                       expected + 1, body.mutation, states_for(rule, states))
            pinned = (body.start, body.end)
            before = evaluate(cfg, rules, rule, states, period, snap, *pinned)
            after = evaluate(cfg, rules, rule, [candidate, *states], period, snap, *pinned)
            token = store.preview(path.name, rule.signature, rule.target, PURPOSE, period, basis, expected,
                                  body.mutation)
        except RuleConflict as exc:
            raise HTTPException(409, str(exc)) from exc
        except (ValueError, RuntimeError) as exc:
            raise HTTPException(422, str(exc)) from exc
        log.info("shared_threshold_preview profile=%s rule=%s dataset_v=%s bound=%s",
                 path.name, body.rule, snap.info()["version"], len(before))
        return {"token": token, "before": before, "after": after, "dataVersion": snap.info()["version"],
                "references": references, "unbound": unbound, "period": period}

    @router.post("/{name}/shared/confirm")
    def shared_confirm(name: str, body: SharedConfirmation, request: Request):
        path, _cfg, _rules, rule, snap, _period, basis, _references, _unbound = load(name, body)

        def current(_mutation, _states):
            latest = load(name, body)
            if latest[6] != basis:
                raise RuleConflict("当前数据、规则绑定或范围已经变化，请重新预览")
            return latest[6]

        try:
            state = store.confirm(path.name, body.token, current, shared=rule.target, actor=trusted_actor(request))
        except RuleConflict as exc:
            raise HTTPException(409, str(exc)) from exc
        except (ValueError, RuntimeError) as exc:
            raise HTTPException(422, str(exc)) from exc
        log.info("shared_threshold_confirm profile=%s rule=%s dataset_v=%s accepted_v=%s operation=%s",
                 path.name, body.rule, snap.info()["version"], state.version, state.operation)
        return {"version": state.version}

    return router
