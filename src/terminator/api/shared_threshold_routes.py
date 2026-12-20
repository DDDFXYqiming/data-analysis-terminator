"""Explicit shared rule review on the existing business-rule confirmation ledger."""
from __future__ import annotations

from contextlib import ExitStack, closing, contextmanager

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field

from terminator.business_rule_audit import public_decision, trusted_actor
from terminator.business_rules import (
    Mutation, RuleConflict, RuleError, RuleStore, fingerprint, observed_rules, period_of, proposed_state,
)
from terminator.config.profile import ProfileError, read_profile
from terminator.data.source import local
from terminator.logger import get_logger
from terminator.analysis.shared_thresholds import PURPOSE, evaluate, locations, plan, read_source, states_for, unbound_metrics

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

    @contextmanager
    def load(name, body):
        path = profile_path(name)
        with ExitStack() as stack:
            try:
                cfg = read_profile(str(path))
                source = stack.enter_context(read_source(path, cfg))
                rules = plan(cfg, source.elastic)
                rule = rules.get(body.rule)
                if rule is None:
                    raise RuleError("本方案没有这条已登记的共享阈值")
                period = period_of(cfg["data"], body.start, body.end)
                references = locations(cfg, {x.metric for x in rule.declaration.bindings})
                unbound = unbound_metrics(cfg, rule)
                basis = fingerprint((name, rule.signature, cfg["data"], cfg["metrics"], source.basis(),
                                     body.start, body.end, references, unbound))
            except (ProfileError, OSError, ValueError, RuntimeError) as exc:
                raise HTTPException(422, str(exc)) from exc
            yield path, cfg, rules, rule, source, period, basis, references, unbound

    @router.get("/{name}/shared/targets")
    def shared_targets(name: str):
        path = profile_path(name)
        try:
            from terminator.api.shared_binding_edit import catalog

            cfg = read_profile(str(path))
            if local(cfg["data"]):
                rules = plan(cfg)
                candidates = catalog(cfg, rules)
            else:
                with read_source(path, cfg) as source:
                    rules = plan(cfg, source.elastic)
                    candidates = catalog(cfg, rules, source=source)
        except (ProfileError, OSError, ValueError, RuntimeError) as exc:
            return {"rules": [], "reason": str(exc)}
        return {"rules": [r.declaration.model_dump() for r in rules.values()], "candidates": candidates,
                "reason": None if rules else "本方案尚未显式登记共享阈值与绑定"}

    @router.post("/{name}/shared/status")
    def shared_status(name: str, body: SharedSelection):
        with load(name, body) as (path, _cfg, _rules, rule, source, period, _basis, references, unbound):
            with closing(store.connect()) as db:
                states = states_for(rule, store.states(db, rule.signature, path.name))
                active = RuleStore.active(states, period)
                def present(state):
                    return public_decision(state, store.evidence(db, state.version), viewer=path.name)
                return {"active": present(active) if active else None, "history": [present(x) for x in states],
                        **source.display(), "references": references, "unbound": unbound, "period": period}

    @router.post("/{name}/shared/preview")
    def shared_preview(name: str, body: SharedPreview):
        with load(name, body) as (path, cfg, rules, rule, source, period, basis, references, unbound):
            with closing(store.connect()) as db:
                expected = store.version(db)
            states = observed_rules(path)
            try:
                candidate = proposed_state(path.name, rule.signature, rule.target, PURPOSE, period,
                                           expected + 1, body.mutation, states_for(rule, states))
                pinned = (body.start, body.end)
                with ExitStack() as stack:
                    execute = source.executor(stack)
                    before = evaluate(cfg, rules, rule, states, period, execute, *pinned)
                    after = evaluate(cfg, rules, rule, [candidate, *states], period, execute, *pinned)
                source.verify()
                token = store.preview(path.name, rule.signature, rule.target, PURPOSE, period, basis, expected,
                                      body.mutation)
            except RuleConflict as exc:
                raise HTTPException(409, str(exc)) from exc
            except (OSError, ValueError, RuntimeError) as exc:
                raise HTTPException(422, str(exc)) from exc
            log.info("shared_threshold_preview profile=%s rule=%s source=%s bound=%s",
                     path.name, body.rule, source.label(), len(before))
            return {"token": token, "before": before, "after": after, **source.display(),
                    "references": references, "unbound": unbound, "period": period}

    @router.post("/{name}/shared/confirm")
    def shared_confirm(name: str, body: SharedConfirmation, request: Request):
        with load(name, body) as (path, _cfg, _rules, rule, source, _period, basis, _references, _unbound):
            def current(_mutation, _states):
                with load(name, body) as latest:
                    if latest[6] != basis:
                        raise RuleConflict("当前数据、规则绑定或范围已经变化，请重新预览")
                    return latest[6]

            try:
                state = store.confirm(path.name, body.token, current, shared=rule.target, actor=trusted_actor(request))
            except RuleConflict as exc:
                raise HTTPException(409, str(exc)) from exc
            except (OSError, ValueError, RuntimeError) as exc:
                raise HTTPException(422, str(exc)) from exc
            log.info("shared_threshold_confirm profile=%s rule=%s source=%s accepted_v=%s operation=%s",
                     path.name, body.rule, source.label(), state.version, state.operation)
            return {"version": state.version}

    return router
