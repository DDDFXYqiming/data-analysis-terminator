"""Versioned business decisions and a data-only overlay for store rankings."""
from __future__ import annotations

import hashlib
import json
import re
import sqlite3
import time
from contextlib import closing
from dataclasses import dataclass, replace
from datetime import date, timedelta
from pathlib import Path
from secrets import token_hex, token_urlsafe
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, TypeAdapter, model_validator

from terminator.analysis.portable.definition import Measure, TEXT
from terminator.analysis.portable.query import Query


class RuleError(ValueError):
    pass


class RuleConflict(RuleError):
    pass


class Contract(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)
    metric: str = Field(pattern=r"^[A-Za-z_][A-Za-z0-9_.-]{0,95}$")
    shop: str
    orders: str
    min_days: str
    max_days: str


class SampleBlock(BaseModel):
    model_config=ConfigDict(extra="forbid",strict=True,frozen=True)
    section:str=Field(pattern=r"^[a-zA-Z_][a-zA-Z0-9_.-]{0,95}$")
    block_id:str=Field(pattern=r"^[a-zA-Z_][a-zA-Z0-9_.-]{0,95}$")
    metric:str=Field(pattern=r"^[a-zA-Z_][a-zA-Z0-9_.-]{0,95}$")
    shop_key_field:str=Field(min_length=1,max_length=96)


class SampleTarget(BaseModel):
    model_config=ConfigDict(extra="forbid",strict=True,frozen=True)
    block:SampleBlock
    ranking:Contract


class NarrativeTarget(BaseModel):
    model_config=ConfigDict(extra="forbid",strict=True,frozen=True)
    section:str=Field(pattern=r"^[a-zA-Z_][a-zA-Z0-9_.-]{0,95}$")


class TerminologyCriterion(BaseModel):
    model_config=ConfigDict(extra="forbid",strict=True,frozen=True)
    source:str=Field(pattern=r"^[㐀-鿿A-Za-z ]{2,36}$")
    preferred:str=Field(pattern=r"^[㐀-鿿A-Za-z ]{2,36}$")
    section:str=Field(pattern=r"^[a-zA-Z_][a-zA-Z0-9_.-]{0,95}$")
    avoid_unsupported_causality:bool=True

    @model_validator(mode="after")
    def meaningful(self):
        if self.source==self.preferred or not self.source.strip() or not self.preferred.strip():
            raise ValueError("请明确业务原词及不相同的推荐用词")
        return self


class ThresholdCriterion(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, frozen=True, allow_inf_nan=False)
    op: Literal["gt", "gte", "lt", "lte"]
    value: int | float = Field(ge=-1_000_000_000_000, le=1_000_000_000_000)


class SharedThresholdTarget(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)
    rule_id: str = Field(pattern=r"^[A-Za-z_][A-Za-z0-9_.-]{0,63}$")
    source: str = Field(pattern=r"^(?:ds|es)_[a-f0-9]{32}$")
    field: str = Field(min_length=1, max_length=96)
    field_type: Literal["integer", "float", "number"]
    unit: str = Field(min_length=1, max_length=30)
    binding_basis: str = Field(pattern=r"^[a-f0-9]{64}$")
    test: ThresholdCriterion | None = None


RuleTarget = Contract | NarrativeTarget | SampleTarget | SharedThresholdTarget
_RULE_TARGET=TypeAdapter(RuleTarget)


class Decision(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)
    scope: Literal["once", "profile", "general"]
    threshold: int | None = Field(default=None,ge=1, le=3650)
    terminology: TerminologyCriterion | None = None
    shared_test: ThresholdCriterion | None = None
    orders_above: int | None = Field(default=None,ge=0,le=100_000_000)
    targets: list[str] = Field(min_length=1, max_length=12)


class Mutation(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)
    action: Literal["apply", "disable", "restore"]
    decision: Decision | None = None
    previous: int | None = Field(default=None, ge=1)
    reason: str = Field(default="", max_length=300)


@dataclass(frozen=True)
class RuleState:
    version: int
    profile: str
    contract: str
    target: RuleTarget
    terminology: TerminologyCriterion | None
    purpose: str
    orders_above: int | None
    scope: str
    period: str
    targets: tuple[str, ...]
    threshold: int | None
    enabled: bool
    operation: str
    restored_from: int | None
    created: int


@dataclass(frozen=True)
class RuleExecutionScope:
    profile: Path
    month: str
    rules: tuple[RuleState, ...]


def fingerprint(value) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False, default=str,
                                     separators=(",", ":")).encode()).hexdigest()


def period_of(data, start=None, end=None) -> str:
    """Only a declared YYYYMM bin or an explicit full month may get a temporary rule."""
    declared = str(data.get("target_month") or "")
    if re.fullmatch(r"20\d{2}(0[1-9]|1[0-2])", declared):
        declared = declared[:4] + "-" + declared[4:]
    elif not re.fullmatch(r"20\d{2}-(0[1-9]|1[0-2])", declared):
        declared = ""
    if not start and not end:
        return declared
    if not start or not end:
        return ""
    try:
        first, last = date.fromisoformat(start), date.fromisoformat(end)
        if first.day != 1:
            return ""
        next_month = (first.replace(day=28)+timedelta(days=4)).replace(day=1)
        if next_month-timedelta(days=1) != last:
            return ""
    except ValueError:
        return ""
    month = first.isoformat()[:7]
    return month if not declared or month == declared else ""


@dataclass(frozen=True)
class OperatingDayBasis:
    declared: frozenset[str] | None
    reviewed_archive: bool=False

    def accepts(self,metric,field):
        if self.declared is not None:
            return field in self.declared
        return self.reviewed_archive and metric=="history_store_ranking" and field=="operating_days"


def operating_day_basis(profile: Path, data: dict) -> OperatingDayBasis:
    """Explicit unit declaration, or the audited legacy handoff's confirmed mapping."""
    key="business_rule_operating_units"
    if key in data:
        units=data[key]
        return OperatingDayBasis(frozenset(k for k,v in units.items() if v=="days") if isinstance(units,dict) else frozenset())
    origin=data.get("history_origin")
    if (not isinstance(origin,str) or not re.fullmatch(r"[a-f0-9]{32}",origin)
        or profile.name!="history_"+hashlib.sha256(origin.encode()).hexdigest()[:16]):
        return OperatingDayBasis(None)
    ledger=rule_directory(profile)/"report_reviews"/"reviews.sqlite3"
    if not ledger.is_file() or ledger.is_symlink():
        return OperatingDayBasis(None)
    try:
        with closing(sqlite3.connect(ledger.absolute().as_uri()+"?mode=ro",uri=True,timeout=0.6)) as db:
            row=db.execute("""SELECT s.payload FROM review_handoffs h
              JOIN archive_reviews a ON a.draft=h.draft JOIN review_store_trials s ON s.draft=h.draft
              WHERE h.profile=? AND h.draft=?""",(profile.name,origin)).fetchone()
        recorded=json.loads(row[0]) if row else {}
        mapped=(((recorded.get("config") or {}).get("mapping") or {}).get("days"))
        verified=(recorded.get("adopted")=="computed" and isinstance(mapped,str) and bool(mapped)
                  and (data.get("field_aliases") or {}).get(mapped)=="operating_days")
    except (OSError,ValueError,TypeError,AttributeError,sqlite3.Error):
        verified=False
    return OperatingDayBasis(None,verified)


def live_operating_day_basis(profile: Path) -> OperatingDayBasis:
    from terminator.config.profile import ProfileError, read_profile

    # Units are an explicit assertion by the source plan/operator. Don't keep a
    # revoked declaration alive in the renderer's frozen/cached plan config.
    try:
        return operating_day_basis(profile,read_profile(str(profile))["data"])
    except (ProfileError,OSError,ValueError,KeyError,TypeError):
        return OperatingDayBasis(frozenset())


OPERATING_UNIT_REQUIRED="营业字段必须明确核准为天；小时或未声明单位的数字不能使用天数门槛"


def ranking_contract(contract: Contract, query: Query, units: OperatingDayBasis) -> str:
    spec = query.spec
    d = next((d for d in spec.dimensions if d.key == contract.shop), None)
    by_key = {m.key: m for m in spec.measures}
    orders, low, high = (by_key.get(k) for k in (contract.orders, contract.min_days, contract.max_days))
    if len(spec.dimensions) != 1 or not d or d.grain or query.types.get(d.field) not in TEXT:
        raise RuleError("须选择具有明确门店分组键的汇总指标")
    if not orders or orders.op != "distinct" or not orders.field or orders.where:
        raise RuleError("须选择无额外分组条件的有效订单去重计数")
    if (not low or not high or low.op != "min" or high.op != "max" or low.field != high.field
            or low.where or high.where or query.types.get(low.field) != "integer"):
        raise RuleError("缺少同一整数营业天数字段的真实上下限；不能拿小时或展示值代替")
    if not units.accepts(contract.metric,low.field):
        raise RuleError(OPERATING_UNIT_REQUIRED)
    if spec.sort and (spec.sort[0].key, spec.sort[0].order) != (orders.key, "desc"):
        raise RuleError("仅可给按有效订单降序的正式榜单使用")
    return fingerprint({"target":contract.model_dump(),"store":d.field,"days":low.field,
                        "orders":orders.field,"fields":{k:query.types.get(k) for k in (d.field,low.field,orders.field)},
                        "filters":[x.model_dump() for x in spec.filters],"time_field":spec.period.field if spec.period else None})


def scoped_signature(contract: Contract, query: Query, purpose: str, units: OperatingDayBasis) -> str:
    ranking=ranking_contract(contract,query,units)
    return ranking if purpose=="ranking" else fingerprint({"metric_contract":ranking,"purpose":purpose})


def exact_ranking_inputs(contract: Contract, query: Query, execute, *, units: OperatingDayBasis) -> tuple[str, dict, int]:
    """Use the same scoped distinct order calculation, not the sum of store subtotals."""
    stamp = ranking_contract(contract, query, units)
    days = next(m.field for m in query.spec.measures if m.key == contract.min_days)
    extra = [Measure(key="rule_present_days",op="present",field=days),Measure(key="rule_all_rows",op="count")]
    if {m.key for m in extra}.intersection(m.key for m in query.spec.measures) or len(query.spec.measures) > 22:
        raise RuleError("此榜单没有足够的独立核对位置")
    complete = replace(query, spec=query.spec.model_copy(update={"limit":1001,"measures":[*query.spec.measures,*extra]}))
    grouped = execute(complete, contract.metric)
    if not grouped.get("complete") or len(grouped["items"]) > 1000 or grouped.get("approximate"):
        raise RuleError("无法为未完整核算的榜单预览影响")
    orders = next(m for m in query.spec.measures if m.key == contract.orders)
    all_scope = replace(query, spec=query.spec.model_copy(update={"dimensions": [],"sort": [],"limit":None,
                                                                 "measures": [orders],"full_group_totals":False}))
    whole = execute(all_scope, contract.metric)
    total = (whole["items"][0] if len(whole["items"])==1 else {}).get(contract.orders)
    if type(total) is not int or total < 0 or whole.get("approximate"):
        raise RuleError("未能确认原范围的有效订单总数")
    return stamp, grouped, total


def disposition(contract: Contract, grouped: dict, total: int, threshold: int | None) -> dict:
    """Read the whole list, move new stores past the ranked stores, never drop their orders."""
    rows = grouped["items"]
    normalized = []
    seen = set()
    for row in rows:
        key = row.get(contract.shop)
        n = row.get(contract.orders)
        if (not isinstance(key,str) or not key.strip() or key in seen or type(n) is not int or n < 0):
            raise RuleError("存在无法确认的门店键或订单数；不补造名次")
        seen.add(key)
        low, high = row.get(contract.min_days), row.get(contract.max_days)
        complete_days = (type(low) in {int,float} and type(high) in {int,float}
                         and low == high and 0 <= low <= 99999 and float(low).is_integer()
                         and row.get("rule_present_days")==row.get("rule_all_rows")
                         and (row.get("rule_all_rows") or 0)>0)
        state = ("ranked" if threshold is None else "missing" if not complete_days
                 else "new" if low < threshold else "ranked")
        visible={k:v for k,v in row.items() if k not in {"rule_present_days","rule_all_rows"}}
        normalized.append({"row":visible,"status":state,"rank":None})
    permitted = [r for r in normalized if r["status"]=="ranked"]
    # The configured order has an exact deterministic tie break in the engine.
    for i, row in enumerate(permitted, 1):
        row["rank"]=i
    new = [r for r in normalized if r["status"]=="new"]
    missing = [r for r in normalized if r["status"]=="missing"]
    return {"rows":[*permitted,*new,*missing],"metric":contract.metric,"store_key":contract.shop,
            "orders_key":contract.orders,"total_orders":total,"ranked":len(permitted),
            "new":len(new),"missing":len(missing),"threshold":threshold}


def proposed_state(profile: str, contract: str, target: RuleTarget, purpose: str, period: str, version: int,
                   mutation: Mutation, states: list[RuleState]) -> RuleState:
    previous=next((s for s in states if s.version==mutation.previous),None)
    if mutation.action=="apply" and mutation.decision and mutation.previous is None:
        d=mutation.decision
        scope,targets,threshold,enabled=d.scope,tuple(sorted(set(d.targets))),d.threshold,True
        scoped_period=period if scope=="once" else ""
        orders_above=d.orders_above
        terminology=d.terminology
        if purpose == "shared_threshold":
            if (not isinstance(target, SharedThresholdTarget) or target.test is not None or d.shared_test is None
                    or terminology is not None or threshold is not None or orders_above is not None
                    or scope != "profile" or targets != (profile,)):
                raise RuleError("共享阈值只可明确确认到本方案已登记的数值规则")
            target = target.model_copy(update={"test": d.shared_test})
        elif d.shared_test is not None:
            raise RuleError("共享阈值条件不能用于其它规则")
        elif purpose=="terminology":
            if not isinstance(target,NarrativeTarget) or not terminology or terminology.section!=target.section or threshold is not None:
                raise RuleError("必须明确适用的新摘要和用词，不能把术语用于其他原文")
        elif purpose=="sample":
            if (not isinstance(target,SampleTarget) or terminology is not None or threshold is None
                or target.block.metric!=target.ranking.metric or scope=="general" or targets!=(profile,)):
                raise RuleError("子表规则只能绑定当前方案已登记的真实表格与门槛")
        elif not isinstance(target,Contract) or terminology is not None or threshold is None:
            raise RuleError("门店规则必须绑定真实榜单，并指定营业天数")
        if (purpose=="exception")!=(orders_above is not None):
            raise RuleError("异常提醒须明确有效订单数下界，排名规则不改变订单口径")
        if scope!="general" and targets!=(profile,):
            raise RuleError("当前方案和仅本期不可包含其他方案")
    elif mutation.action in {"disable","restore"} and previous and previous.profile==profile and not mutation.decision:
        scope,targets,threshold,scoped_period=previous.scope,previous.targets,previous.threshold,previous.period
        enabled=mutation.action=="restore"
        orders_above=previous.orders_above
        terminology=previous.terminology
        if purpose == "shared_threshold":
            if (not isinstance(target, SharedThresholdTarget) or not isinstance(previous.target, SharedThresholdTarget)
                    or previous.target.model_copy(update={"test": None}) != target):
                raise RuleConflict("该历史版本不属于此方案当前数据源及字段")
            target = previous.target
        latest=next((x for x in states if (x.profile,x.scope,x.period)==(profile,scope,scoped_period)),None)
        if not enabled and latest!=previous:
            raise RuleConflict("该版本已被替代，不能停用当前规则")
    else:
        raise RuleConflict("规则版本或确认方式不匹配")
    if profile not in targets or (scope=="once" and (not scoped_period or scoped_period!=period)):
        raise RuleConflict("仅本期需要确认一个明确的完整月份，且不能跨期改规则")
    return RuleState(version,profile,contract,target,terminology,purpose,orders_above,scope,scoped_period,targets,threshold,enabled,
                     mutation.action,previous.version if previous else None,int(time.time()))


class RuleStore:
    """Only explicit, single-use confirmation can append events; uploaded files and models never call it."""
    def __init__(self, path: Path):
        self.path = path

    def connect(self):
        self.path.parent.mkdir(parents=True,exist_ok=True)
        db=sqlite3.connect(self.path,timeout=8)
        db.row_factory=sqlite3.Row
        db.executescript("""
          CREATE TABLE IF NOT EXISTS decisions(
            version INTEGER PRIMARY KEY AUTOINCREMENT, profile TEXT NOT NULL, contract TEXT NOT NULL, target TEXT NOT NULL, purpose TEXT NOT NULL, orders_above INTEGER, terminology TEXT,
            scope TEXT NOT NULL, period TEXT NOT NULL, targets TEXT NOT NULL, threshold INTEGER,
            enabled INTEGER NOT NULL, operation TEXT NOT NULL, restored_from INTEGER, created INTEGER NOT NULL);
          CREATE TABLE IF NOT EXISTS rule_preview(
            token TEXT PRIMARY KEY, profile TEXT NOT NULL, contract TEXT NOT NULL, target TEXT NOT NULL, purpose TEXT NOT NULL, period TEXT NOT NULL,
            basis TEXT NOT NULL, expected_version INTEGER NOT NULL, proposal TEXT NOT NULL,
            expires INTEGER NOT NULL, result_version INTEGER);
          CREATE TABLE IF NOT EXISTS decision_evidence(
            version INTEGER PRIMARY KEY REFERENCES decisions(version),
            record TEXT NOT NULL);
          CREATE TABLE IF NOT EXISTS rule_preview_source(
            token TEXT PRIMARY KEY REFERENCES rule_preview(token),
            source TEXT NOT NULL);
        """)
        return db

    @staticmethod
    def decode(row):
        return RuleState(**{**dict(row),"target":_RULE_TARGET.validate_json(row["target"]),
                            "terminology":TerminologyCriterion.model_validate_json(row["terminology"]) if row["terminology"] else None,
                            "targets":tuple(json.loads(row["targets"])),"enabled":bool(row["enabled"])})

    @staticmethod
    def evidence(db, version: int) -> dict | None:
        row = db.execute("SELECT record FROM decision_evidence WHERE version=?", (version,)).fetchone()
        return json.loads(row[0]) if row else None

    def version(self, db) -> int:
        return db.execute("SELECT coalesce(max(version),0) FROM decisions").fetchone()[0]

    def states(self, db, contract: str, profile: str) -> list[RuleState]:
        states=[self.decode(r) for r in db.execute("SELECT * FROM decisions WHERE contract=? ORDER BY version DESC",(contract,))]
        return [s for s in states if is_applicable(self.path.parent, profile, s)]

    @staticmethod
    def active(states: list[RuleState], period: str) -> RuleState | None:
        # A new local state supersedes the preceding same scope; disabling a
        # period override reveals the previous applicable permanent rule.
        seen=set()
        for scope in ("once","profile","general"):
            for state in states:
                if state.scope != scope or (scope=="once" and (not period or period!=state.period)):
                    continue
                slot=(state.profile,state.scope,state.period)
                if slot in seen:
                    continue
                seen.add(slot)
                if state.enabled:
                    return state
        return None

    def preview(self, profile, contract, target: RuleTarget, purpose, period, basis, expected, mutation: Mutation, *, source=None):
        token=token_urlsafe(24)
        with closing(self.connect()) as db,db:
            db.execute("BEGIN IMMEDIATE")
            db.execute("DELETE FROM rule_preview_source WHERE token IN "
                       "(SELECT token FROM rule_preview WHERE expires<? AND result_version IS NULL)", (int(time.time()),))
            db.execute("DELETE FROM rule_preview WHERE expires<? AND result_version IS NULL",(int(time.time()),))
            if self.version(db)!=expected:
                raise RuleConflict("规则发生变化，请重新预览")
            db.execute("INSERT INTO rule_preview VALUES(?,?,?,?,?,?,?,?,?,?,NULL)",
                (token,profile,contract,target.model_dump_json(),purpose,period,basis,expected,mutation.model_dump_json(),int(time.time())+300))
            if source:
                db.execute("INSERT INTO rule_preview_source VALUES(?,?)", (token, json.dumps(source, ensure_ascii=False)))
        return token

    def confirm(self, profile, token, basis_now, *, sample: SampleTarget | None = None,
                shared: SharedThresholdTarget | None = None, actor=None):
        with closing(self.connect()) as db,db:
            db.execute("BEGIN IMMEDIATE")
            row=db.execute("SELECT * FROM rule_preview WHERE profile=? AND token=?",(profile,token)).fetchone()
            if not row:
                raise RuleConflict("预览已不存在或不属于本方案")
            if ((row["purpose"]=="sample")!=(sample is not None)
                or (sample is not None and _RULE_TARGET.validate_json(row["target"])!=sample)):
                raise RuleConflict("预览不属于这张已登记子表")
            if ((row["purpose"] == "shared_threshold") != (shared is not None)
                    or (shared is not None and _RULE_TARGET.validate_json(row["target"]) != shared)):
                raise RuleConflict("预览不属于此方案、源字段或共享阈值")
            if row["result_version"] is not None:
                return self.decode(db.execute("SELECT * FROM decisions WHERE version=?",(row["result_version"],)).fetchone())
            if row["expires"]<int(time.time()) or self.version(db)!=row["expected_version"]:
                raise RuleConflict("数据、配置或规则已变化，请重新预览")
            mutation=Mutation.model_validate_json(row["proposal"])
            old=self.states(db,row["contract"],profile)
            if basis_now(mutation,old)!=row["basis"]:
                raise RuleConflict("数据、配置或规则已变化，请重新预览")
            next_state=proposed_state(profile,row["contract"],_RULE_TARGET.validate_json(row["target"]),
                                      row["purpose"],row["period"],row["expected_version"]+1,mutation,old)
            same=next((s for s in old if (s.profile,s.scope,s.period)==(profile,next_state.scope,next_state.period)),None)
            if (same and same.target == next_state.target
                    and (same.threshold,same.targets,same.enabled,same.orders_above,same.terminology)
                    == (next_state.threshold,next_state.targets,next_state.enabled,next_state.orders_above,next_state.terminology)):
                version=same.version
            else:
                version=db.execute("INSERT INTO decisions(profile,contract,target,purpose,orders_above,terminology,scope,period,targets,threshold,enabled,operation,restored_from,created) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                                   (profile,next_state.contract,next_state.target.model_dump_json(),next_state.purpose,next_state.orders_above,
                                    next_state.terminology.model_dump_json() if next_state.terminology else None,
                                    next_state.scope,next_state.period,
                                    json.dumps(next_state.targets),next_state.threshold,int(next_state.enabled),next_state.operation,
                                    next_state.restored_from,next_state.created)).lastrowid
                origin = db.execute("SELECT source FROM rule_preview_source WHERE token=?", (token,)).fetchone()
                evidence = {"receipt": token_hex(16), "actor": actor, "reason": mutation.reason.strip(),
                            "period": row["period"],
                            "source": json.loads(origin[0]) if origin else None}
                db.execute("INSERT INTO decision_evidence VALUES(?,?)", (version, json.dumps(evidence, ensure_ascii=False)))
            db.execute("DELETE FROM rule_preview_source WHERE token=?", (token,))
            db.execute("UPDATE rule_preview SET result_version=? WHERE token=?",(version,token))
            return self.decode(db.execute("SELECT * FROM decisions WHERE version=?",(version,)).fetchone())

def approved_rule_scope(directory: Path, owner: str) -> set[str]:
    policy=directory/"business_rule_edit_scope.json"
    try:
        value=json.loads(policy.read_text()).get(owner,[])
    except (ValueError,OSError,AttributeError):
        return set()
    return {x for x in value if isinstance(x,str)} if isinstance(value,list) else set()


def is_applicable(directory: Path, profile: str, state: RuleState) -> bool:
    return profile in state.targets and (state.scope!="general" or profile==state.profile
                                         or profile in approved_rule_scope(directory,state.profile))


def rule_directory(profile: Path) -> Path:
    return profile.parent.parent/"data"


def observed_rules(profile: Path) -> list[RuleState]:
    """Project operator permissions are checked again on every application."""
    directory=rule_directory(profile)
    path=directory/"business_rules.sqlite3"
    if not path.exists():
        return []
    store=RuleStore(path)
    with closing(store.connect()) as db:
        states=[store.decode(r) for r in db.execute("SELECT * FROM decisions ORDER BY version DESC")]
    return [s for s in states if is_applicable(directory,profile.name,s)]


def rule_policy_basis(profile: Path, rules) -> str:
    pieces=[]
    if any(s.purpose=="sample" for s in rules):
        from terminator.business_rule_subtable import stable_shop_fields

        pieces.append(fingerprint(sorted(stable_shop_fields(rule_directory(profile),profile.name))))
    numeric=[s.target.ranking if isinstance(s.target,SampleTarget) else s.target
             for s in rules if s.purpose in {"ranking","exception","sample"}]
    if numeric:
        from terminator.config.profile import ProfileError, read_profile

        try:
            cfg=read_profile(str(profile))
            units=operating_day_basis(profile,cfg["data"])
            metrics={m.get("id"):{x.get("key"):x.get("field") for x in m.get("measures",[])}
                     for m in cfg["metrics"]["metrics"]}
            unchecked={c.metric for c in numeric if not units.accepts(c.metric,metrics.get(c.metric,{}).get(c.min_days))}
        except (ProfileError,OSError,ValueError,KeyError,TypeError):
            unchecked={c.metric for c in numeric}
        if unchecked:
            # Invalidate only old results that may have used unproven units.
            # Existing checked archives for still-attested fields keep their exact basis.
            pieces.append("unit-not-attested-v1:"+fingerprint(sorted(unchecked)))
    return ":".join(pieces)


def rule_state_revision(profile: Path, rules) -> str:
    revision=",".join(str(s.version) for s in rules)
    policy=rule_policy_basis(profile,rules)
    return revision+":"+policy if policy else revision


def rule_revision(profile: Path, purpose: str = "") -> str:
    return rule_state_revision(profile,[s for s in observed_rules(profile) if not purpose or s.purpose==purpose])


def ranking_overlay(query: Query, metric: str, period: str, rules: list[RuleState], execute, *, units: OperatingDayBasis) -> dict | None:
    related=[s for s in rules if s.purpose=="ranking" and s.target.metric==metric]
    if not related:
        return None
    matching=[]
    invalid_unit=False
    for contract in {s.target for s in related}:
        try:
            signature=ranking_contract(contract,query,units)
        except RuleError as exc:
            invalid_unit|=str(exc)==OPERATING_UNIT_REQUIRED
            continue
        active=RuleStore.active([s for s in related if s.contract==signature],period)
        if active:
            matching.append(active)
    if not matching:
        if any(RuleStore.active([s for s in related if s.contract==sig],period)
               for sig in {s.contract for s in related}):
            raise RuleError(OPERATING_UNIT_REQUIRED if invalid_unit else "已确认规则所需的字段或口径发生变化")
        return None
    if len(matching)!=1:
        raise RuleError("当前榜单的业务规则相互冲突，请先人工核对")
    state=matching[0]
    _,grouped,total=exact_ranking_inputs(state.target,query,execute,units=units)
    return {**disposition(state.target,grouped,total,state.threshold),"rule_version":state.version,"period":period}


def report_rankings(profile: Path, context: dict, metrics: list[dict], result: dict, rules, *, confirmed_month: str | None = None) -> dict:
    """Attach only a typed presentation result; raw metrics/rows stay unchanged."""
    from terminator.analysis.portable.definition import AnalysisSpec
    from terminator.analysis.portable.duckdb import execute
    from terminator.analysis.portable.query import bind
    from terminator.data import dataset
    from terminator.data.source import local
    from terminator.logger import get_logger

    if not local(context["data_profile"]):
        return result
    if not rules:
        return result
    units=live_operating_day_basis(profile)
    month=confirmed_month if confirmed_month is not None else period_of(context["data_profile"],context.get("start_date"),context.get("end_date"))
    log=get_logger(__name__)
    output=dict(result)
    for metric in metrics:
        mid=metric["id"]
        if mid not in output or output[mid].get("_error") or metric.get("module")!="aggregate":
            continue
        related=[s for s in rules if s.purpose=="ranking" and s.target.metric==mid]
        if not related:
            continue
        try:
            spec=AnalysisSpec.model_validate({k:v for k,v in metric.items() if k not in {"id","module","title","desc"}})
            query=bind(spec,context)
            snapshot=context.get("snapshot") or dataset.current(profile,context["data_profile"])
            if output[mid].get("version")!=snapshot.version or output[mid].get("datasetId")!=snapshot.dataset:
                raise RuleConflict("真实结果的数据版已变化，请重新运行")
            with closing(dataset.connect(snapshot.path)) as conn:
                result_view=ranking_overlay(query,mid,month,related,lambda q,m:execute(q,m,snapshot,connection=conn),units=units)
            if result_view:
                output[mid]={**output[mid],"businessRanking":result_view}
                log.info("business ranking profile=%s metric=%s version=%d dataset=%s period=%s orders=%d",
                         profile.name,mid,result_view["rule_version"],snapshot.version,month,result_view["total_orders"])
        except (ValueError,RuntimeError) as exc:
            output[mid]={**output[mid],"businessRanking":{"review":str(exc)}}
    return output


def ranking_table(result: dict, block: dict):
    """Project only plain tables of the selected ranking metric, never rewrite raw rows."""
    rank=result.get("businessRanking")
    if (not isinstance(rank,dict) or block.get("business_ranking") is False or block.get("rows") not in (None,"","items")
        or block.get("nested") or block.get("row_filter") or block.get("table_order") or block.get("table_view")
        or block.get("detail_fields") or result.get("pivotSeries")):
        return None
    if "review" in rank:
        return {"review":OPERATING_UNIT_REQUIRED if rank["review"]==OPERATING_UNIT_REQUIRED else "门店排行规则需要人工核对，未将旧排名显示为已应用"}
    columns=block.get("columns") or []
    keys={c["key"] for c in columns if isinstance(c,dict) and c.get("key") and not c.get("header_hidden")}
    if keys and not {rank["store_key"],rank["orders_key"]}<=keys:
        return None
    return {"rows":[{**entry["row"],"rule_rank":entry["rank"] if entry["rank"] is not None
                      else ("新店单列" if entry["status"]=="new" else "缺依据，待人工核对")} for entry in rank["rows"]],
            "column":{"key":"rule_rank","label":"正式名次","number_display":{"kind":"raw"}},
            "note":f"规则 v{rank['rule_version']} · {rank['period'] or '本次数据'} · "
                   f"{rank['threshold']} 天以下单列 {rank['new']} 家，缺依据 {rank['missing']} 家；"
                   f"全部范围有效订单 {rank['total_orders']:,}，不因单列减少。"}
