"""Review explicit same-month class mappings, without making or applying a judgment."""
from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path

from terminator.analysis.metrics.standalone.contributions import docs
from terminator.analysis.portable import AnalysisSpec, Condition, Measure
from terminator.analysis.portable.query import bind
from terminator.data.dataset import DatasetVersionUnavailable
from terminator.data.link_sources import auxiliary_at_version, check_columns, key_of, keys, snapshot_rows, type_family

SUMMARY = {
    "matched": "与字典一致",
    "candidates": "分类差异候选",
    "unmatched": "账期及规则键未命中",
    "unmapped": "字典未维护建议分类",
    "conflicts": "字典建议冲突",
    "duplicateRules": "字典重复规则",
    "missingKey": "待核对数据缺规则键",
    "invalidPeriod": "待核对数据缺有效账期",
    "missingObserved": "原分类未填或为未知标记",
    "invalidObserved": "原分类不是有效分类标签",
    "invalidRule": "字典建议不是有效分类标签",
}
_LABEL_LIMIT = 100
_MONTH = re.compile(r"([1-9][0-9]{3})-?(0[1-9]|1[0-2])\Z", re.ASCII)


@dataclass(frozen=True)
class Policy:
    left: list[str]
    right: list[str]
    main_month: str
    aux_month: str
    observed: str
    expected: str
    rule_filter: Condition | None
    unknown: frozenset[str]
    pin: int | None
    limit: int


def _name(value) -> bool:
    return isinstance(value, str) and 1 <= len(value) <= 160 and value.strip() == value and value.isprintable()


def configuration(params: dict) -> Policy:
    left = keys(params.get("review_main_keys"), maximum=3)
    right = keys(params.get("review_dict_keys"), maximum=3)
    main_month, aux_month = params.get("review_month_field"), params.get("review_dict_month_column")
    observed, expected = params.get("review_original_field"), params.get("review_expected_column")
    if len(left) != len(right) or not all(_name(key) for key in (*left, *right, main_month, aux_month, observed, expected)):
        raise ValueError("请配对两侧同样数量的规则键，并填写各自的账期和分类字段")
    if main_month in left or aux_month in right or main_month == observed or expected in [aux_month, *right]:
        raise ValueError("账期是独立匹配条件，不要重复填入规则键；建议分类不能用键或账期列")
    field, value = params.get("review_include_field"), params.get("review_include_value")
    if (field is None) != (value is None) or field is not None and (not _name(field) or not _name(value)):
        raise ValueError("只选业务记录时请同时填写分类筛选字段和值")
    unknown = params.get("review_unknown_values", [])
    if not isinstance(unknown, list) or len(unknown) > 20 or any(not _name(v) or len(v) > _LABEL_LIMIT for v in unknown):
        raise ValueError("未分类标记最多 20 个，每项最多 100 字")
    limit, pin = params.get("review_limit", 200), params.get("review_aux_version")
    if type(limit) is not int or not 1 <= limit <= 1000:
        raise ValueError("复核明细与流向分组展示上限为 1–1000")
    if pin is not None and (type(pin) is not int or not 1 <= pin <= 2**31 - 1):
        raise ValueError("固定字典版本须为正整数")
    rule_filter = Condition(field=field, op="eq", value=value) if field is not None else None
    return Policy(left, right, main_month, aux_month, observed, expected, rule_filter, frozenset(unknown), pin, limit)


def _period(value):
    match = _MONTH.fullmatch(value.strip()) if isinstance(value, str) else None
    return f"{match[1]}-{match[2]}" if match else None


def _label(value):
    if value is None or isinstance(value, str) and not value.strip():
        return None, False
    if not isinstance(value, str) or len(value.strip()) > _LABEL_LIMIT or not value.strip().isprintable():
        return None, True
    return value.strip(), False


@dataclass
class Mapping:
    rows: list[int] = field(default_factory=list)
    count: int = 0
    suggestion: str | None = None
    invalid: bool = False
    conflict: bool = False

    def collect(self, raw, row):
        label, invalid = _label(raw)
        if self.count and label != self.suggestion:
            self.conflict = True
        elif not self.count:
            self.suggestion = label
        self.invalid |= invalid
        self.count += 1
        if len(self.rows) < 4:
            self.rows.append(row)

    def state(self):
        if self.conflict:
            return "conflicts"
        if self.count > 1:
            return "duplicateRules"
        if self.invalid:
            return "invalidRule"
        if self.suggestion is None:
            return "unmapped"
        return "matched"


class ClassificationReview:
    module = "classification_review"
    DIRECT_LOCAL_ACCESS = True
    PARAM_SCHEMA = {
        "title": docs("string", "指标名称"),
        "review_main_keys": docs("array", "主表规则键（按先后顺序）", True, itemType="string"),
        "review_dict_keys": docs("array", "字典规则键（同顺序对应）", True, itemType="string"),
        "review_month_field": docs("string", "主表账期码", True),
        "review_dict_month_column": docs("string", "字典账期码", True),
        "review_original_field": docs("string", "主表实际分类", True),
        "review_expected_column": docs("string", "字典建议分类", True),
        "review_include_field": docs("string", "可选：只取某类记录的主表字段"),
        "review_include_value": docs("string", "可选：该类记录的字段值"),
        "review_unknown_values": docs("array", "不作候选的未分类标记", itemType="string"),
        "review_aux_version": docs("integer", "固定辅助字典版本；留空随最新"),
        "review_limit": docs("integer", "最多展示多少条证据／流向组，不影响汇总", default=200),
    }
    PARAM_KEYS = tuple(PARAM_SCHEMA)

    def build_query(self, definition, context):
        return None

    def normalize(self, definition, response, context):
        if definition.inputs or definition.params.get("scope", "default") != "default":
            raise ValueError("分类核对只用当前方案的授权账期和辅助字典，不绑定上游或改为范围外数据")
        policy = configuration(definition.params)
        primary, aux = context.get("snapshot"), context.get("aux_snapshot")
        missing = None
        if not primary:
            missing = ("missing_source", "主数据尚无有效版本，不能判断分类")
        elif policy.pin is not None:
            if not context.get("profile_path"):
                raise ValueError("无法确认所选字典版本属于当前方案")
            try:
                aux = auxiliary_at_version(Path(context["profile_path"]), context["data_profile"], policy.pin)
            except DatasetVersionUnavailable:
                aux = None
                missing = ("version_unavailable", "选择的辅助字典版本不可用，没有换用最新版本")
        if not aux and not missing:
            missing = ("missing_source", "辅助字典未接入，不能判断分类")
        if not missing and not set([*policy.right, policy.aux_month, policy.expected]) <= aux.schema.keys():
            missing = ("missing_columns", "当前辅助字典缺所选账期、业务键或建议分类列；不能判断分类")
        base = {"classificationReview": True, "mainVersion": primary.version if primary else None,
                "auxVersion": aux.version if aux else None, "requestedAuxVersion": policy.pin}
        if missing:
            return {**dict.fromkeys(("totalRows", *SUMMARY), None), **base, "status": missing[0], "scope": missing[1],
                    "summaryRows": [], "flowRows": [], "reviewRows": [], "candidateRows": [], "truncatedRowSets": []}
        return {**base, **_compare(policy, primary, aux, context),
                "scope": f"主表 v{primary.version} · 辅助字典 v{aux.version}。"
                         "按同一账期和成对规则键比较，只反映字典差异，不判定真实错分或修改主表。"}


def _compare(policy, primary, aux, context):
    filters = [policy.rule_filter] if policy.rule_filter else []
    query = bind(AnalysisSpec(measures=[Measure(key="records", op="count")], filters=filters), context)
    left = list(dict.fromkeys([*policy.left, policy.main_month, policy.observed]))
    right = list(dict.fromkeys([*policy.right, policy.aux_month, policy.expected]))
    check_columns(primary, left)
    check_columns(aux, right)
    if any(name not in query.types or type_family(query.types[name]) != "text"
           or type_family(primary.schema[name]) != "text" for name in left) or any(
           type_family(aux.schema[name]) != "text" for name in right):
        raise ValueError("两侧规则键、账期与分类须使用当前已声明文本字段")
    rules = {}
    for pos, row in snapshot_rows(aux, right):
        month, key = _period(row[policy.aux_month]), key_of(row, policy.right)
        if key is not None and month is not None:
            rules.setdefault((month, *key), Mapping()).collect(row[policy.expected], pos)
    review, candidates, totals, flows = [], [], Counter(), Counter()
    for pos, row in snapshot_rows(primary, left, query):
        month, key = _period(row[policy.main_month]), key_of(row, policy.left)
        original, invalid = _label(row[policy.observed])
        rule = rules.get((month, *key)) if month is not None and key is not None else None
        rule_state = rule.state() if rule else None
        if month is None:
            state = "invalidPeriod"
        elif key is None:
            state = "missingKey"
        elif rule is None:
            state = "unmatched"
        elif rule_state != "matched":
            state = rule_state
        elif invalid:
            state = "invalidObserved"
        elif original is None or original in policy.unknown:
            state = "missingObserved"
        else:
            state = "matched" if original == rule.suggestion else "candidates"
        totals[state] += 1
        if state == "candidates":
            flows[(month, original, rule.suggestion)] += 1
        if state != "matched" and (len(review) < policy.limit or state == "candidates" and len(candidates) < policy.limit):
            evidence = {"period": month, "sourceRow": pos, "reason": SUMMARY[state], "state": state,
                        "original": original, "suggested": rule.suggestion if rule_state == "matched" else None,
                        "dictionaryRows": "、".join(map(str, rule.rows)) if rule else ""}
            if len(review) < policy.limit:
                review.append(evidence)
            if state == "candidates" and len(candidates) < policy.limit:
                candidates.append(evidence)
    total_rows = sum(totals.values())
    groups = [{"period": p, "original": old, "suggested": new, "count": count}
              for (p, old, new), count in sorted(flows.items(), key=lambda item: (item[0][0], -item[1], item[0][1:]))]
    summary = {"totalRows": total_rows, **{key: totals[key] for key in SUMMARY}}
    return {**summary, "summaryRows": [{**summary, "mainVersion": primary.version, "auxVersion": aux.version}],
            "status": "partial" if total_rows > totals["matched"] + totals["candidates"] else ("ok" if total_rows else "empty"),
            "reviewRows": review, "candidateRows": candidates, "flowRows": groups[:policy.limit],
            "truncatedRowSets": [name for name, length in
                                 (("reviewRows", total_rows - totals["matched"]), ("flowRows", len(groups)),
                                  ("candidateRows", totals["candidates"]))
                                 if length > policy.limit]}
