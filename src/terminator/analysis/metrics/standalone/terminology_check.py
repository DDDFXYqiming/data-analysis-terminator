from __future__ import annotations

import re
from typing import Any

from terminator.config.schema import MetricDefinition

_CUES = re.compile(r"(?:主题是|首位是|主要是|集中在|包括|例如|比如|尤其是|其中)")
_RUN = re.compile(r"[\u4e00-\u9fff]{2,24}")
_SPLIT = re.compile(r"[与和及等的、]")
_CLAUSE = re.compile(r"(?<=[，。；！？,;!?])|\n")
_BLOCK_CHARS = frozenset("的了是在和与及或并而但因则均也都其该各每已将把被由从于对向给让使能可需应要不无未等后期占较达共至超近余工")
_SUFFIX_CHARS = frozenset("量数比占")
_SUFFIXES = ("记录量", "记录数", "数量", "占比", "比例", "诉求", "问题", "业务", "情况", "分类", "省份", "最高", "最低", "最大", "最小", "最多", "最少", "首位", "其后", "分列", "合计", "共计")
_STOPWORDS = frozenset("占比 比例 记录 数量 数量 主题 诉求 问题 业务 情况 分类 省份 合计 共计 分别 主要 集中 明显 上升 下降 增长 减少 增加 持平 波动 趋势 排名 首位 最高 最低 最多 最少 全量 总量 本月 上月 本期 同期 累计 平均 部分 相关 涉及 反映 体现 说明 表示 需要 建议 关注 重点 方面 层面 维度 结构 幅度 方向 其他 其余 整体 总体 全部 以上 以下 之间 超过 接近 达到 约为 左右 各级 各项 两类 三项 四项 多项 少数 多数 信息 不足 归并 待归并 未命中 已命中 覆盖 兜底 无主题 主题覆盖 命中率 未命中率 主题词 关键词 场景词 敏感词 热点 画像 问题清单 治理动作 治理建议 月度变化 业务对象 分布 构成 特征 差异".split())
DEFAULT_TAG_FIELDS = ("topic", "object", "category", "subcategory")
_MIN_KEEP = 20
_MAX_TERMS = 8
_MAX_RAW = 2
_LIMIT = 20
TERMINAL = frozenset({"tag_hit", "raw_hit", "no_match"})
_PENDING = frozenset({"truncated", "budget", "error"})


def policy(params, data):
    """Resolve a saved named policy or explicit per-chapter limits; never exceed the same hard cap."""
    name = params.get("terminology_policy")
    if name is not None:
        policies = data.get("terminology_policies")
        if not isinstance(name, str) or not isinstance(policies, dict) or not isinstance(raw := policies.get(name), dict):
            raise ValueError("找不到本方案已保存的术语策略")
        if raw.keys() - {"max_terms", "max_raw"}:
            raise ValueError("术语策略只允许设置候选上限和原文查询次数")
    else:
        raw = {}
    terms = params.get("terminology_max_terms", raw.get("max_terms", _MAX_TERMS))
    queries = params.get("terminology_max_raw", raw.get("max_raw", _MAX_RAW))
    if (type(terms) is not int or not 1 <= terms <= _LIMIT
            or type(queries) is not int or not 0 <= queries <= _LIMIT):
        raise ValueError("术语策略候选数须为 1–20，原文查询次数须为 0–20")
    return terms, queries


def _accept(term: str, blocked: set[str]) -> bool:
    if term in blocked or term in _STOPWORDS:
        return False
    if any(char in _BLOCK_CHARS for char in term):
        return False
    if term[-1] in _SUFFIX_CHARS:
        return False
    if any(term.endswith(suffix) for suffix in _SUFFIXES):
        return False
    return not any(len(item) >= 3 and item != term and term in item for item in blocked)


def _clean_terms(values: Any) -> list[str]:
    found: list[str] = []
    for value in values:
        term = str(value or "").strip()
        if not 2 <= len(term) <= 8:
            continue
        if any(not "\u4e00" <= char <= "\u9fff" for char in term):
            continue
        if term not in found:
            found.append(term)
    return found


def extract_candidates(text: str, known: list[str] | tuple[str, ...] = ()) -> list[str]:
    body = str(text or "")
    blocked = {str(item) for item in known if str(item)}
    found = [term for term in _clean_terms(known) if term in body and _accept(term, blocked - {term})]
    for cue in _CUES.finditer(body):
        run = _RUN.match(body, cue.end())
        if not run:
            continue
        for piece in _SPLIT.split(run.group(0)):
            if not piece or piece in found or not _accept(piece, blocked):
                continue
            found.append(piece)
    return found


def _clauses(text: str) -> list[str]:
    return [part for part in _CLAUSE.split(text) if part]


def _known(context: dict[str, Any]) -> list[str]:
    profile = context.get("data_profile") or {}
    known: list[str] = []
    meanings = profile.get("theme_meanings") or {}
    if isinstance(meanings, dict):
        known.extend(str(key) for key in meanings)
    for key in ("theme_fallbacks", "cause_tags", "action_tags", "scene_tags", "tag_options"):
        value = profile.get(key)
        if isinstance(value, (list, tuple)):
            known.extend(str(item) for item in value)
    for value in (profile.get("labels") or {}).values():
        if isinstance(value, dict):
            known.extend(str(item) for item in value.values())
        elif isinstance(value, (list, tuple)):
            known.extend(str(item) for item in value)
    return sorted({item for item in known if item})


def _count(es: Any, index: str, query: dict[str, Any]) -> bool:
    reply = es.count(index=index, query=query)
    count = reply.get("count")
    if (reply.get("timed_out") or reply.get("error") or (reply.get("_shards") or {}).get("failed")
            or type(count) is not int or count < 0):
        raise ValueError("术语计数结果不完整")
    return count > 0


def _tag_hit(es: Any, index: str, term: str, tag_fields) -> bool | None:
    complete = True
    for field in tag_fields:
        try:
            if _count(es, index, {"term": {field: term}}):
                return True
        except Exception:
            complete = False
    return False if complete else None


def _raw_hit(es: Any, index: str, field: str, term: str) -> bool:
    return _count(es, index, {"wildcard": {field: {"value": "*%s*" % term}}})


def audit_candidates(terms, es, index, *, field="content", tag_fields=DEFAULT_TAG_FIELDS,
                     max_terms=_MAX_TERMS, max_raw=_MAX_RAW, previous=None):
    """One disposition per term. Completed dispositions can be read only from a verified receipt."""
    states = {}
    capped = max(1, min(int(max_terms or _MAX_TERMS), _LIMIT))
    raw_budget = max(0, min(int(max_raw or 0), _LIMIT))
    for pos, term in enumerate(terms):
        former = (previous or {}).get(term)
        if former in TERMINAL:
            states[term] = former
        elif pos >= capped:
            states[term] = "truncated"
        elif es is None:
            states[term] = "error"
        else:
            tagged = _tag_hit(es, index, term, tag_fields)
            if tagged:
                states[term] = "tag_hit"
            elif raw_budget <= 0:
                states[term] = "error" if tagged is None else "budget"
            else:
                raw_budget -= 1
                try:
                    found = _raw_hit(es, index, field, term)
                except Exception:
                    states[term] = "error"
                    continue
                states[term] = "raw_hit" if found else "error" if tagged is None else "no_match"
    return states


def counts(states):
    totals = {k: sum(v == k for v in states.values()) for k in TERMINAL | _PENDING}
    return {
        "candidate_total": len(states), "truncated_terms": totals["truncated"],
        "tag_checked": totals["tag_hit"], "raw_checked": totals["raw_hit"] + totals["no_match"],
        "no_match_terms": totals["no_match"], "query_errors": totals["error"],
        "skipped_terms": totals["budget"], "checked_terms": sum(totals[k] for k in TERMINAL),
        "manual_review": bool(totals["truncated"] or totals["budget"] or totals["error"] or totals["no_match"]),
    }


def check_terminology(
    text: str,
    es: Any,
    index: str,
    known: list[str] | tuple[str, ...] = (),
    field: str = "content",
    max_terms: int = _MAX_TERMS,
    max_raw: int = _MAX_RAW,
    min_keep: float = 0.5,
    tag_fields: tuple[str, ...] | list[str] = DEFAULT_TAG_FIELDS,
    *,
    retain_states: bool = False,
) -> dict[str, Any]:
    original = str(text or "")
    states = audit_candidates(extract_candidates(original, known), es, index, field=field, tag_fields=tag_fields,
                              max_terms=max_terms, max_raw=max_raw)
    result: dict[str, Any] = {"text": original, "dropped_terms": [], "text_kept": False, **counts(states)}
    if retain_states:
        result["_term_states"] = states
    missing = [term for term, state in states.items() if state == "no_match"]
    if not missing:
        return result
    parts = _clauses(original)
    dropped: set[str] = set()
    entries: list[dict[str, Any]] = []
    for term in missing:
        for part in parts:
            if term in part and part not in dropped:
                dropped.add(part)
                entries.append({"term": term, "clause": part.strip()})
    cleaned = "".join(part for part in parts if part not in dropped)
    cleaned = re.sub(r"[，；、,;]+$", "。", cleaned).strip()
    bare = re.sub(r"[\s，。；！？,;!?]", "", original)
    kept = not cleaned or len(re.sub(r"[\s。，；！？,;!?]", "", cleaned)) < max(_MIN_KEEP, len(bare) * float(min_keep or 0.5))
    result["dropped_terms"] = entries
    if kept:
        result["text_kept"] = True
        return result
    result["text"] = re.sub(r"。[，；、]+", "。", cleaned)
    return result


class Module:
    module = "terminology_check"
    PARAM_KEYS = ("tag_fields", "field", "known_terms", "max_terms", "max_raw", "min_keep", "text")

    def build_query(self, definition: MetricDefinition, context: dict[str, Any]) -> None:
        return None

    def normalize(self, definition: MetricDefinition, response: dict[str, Any], context: dict[str, Any]) -> dict[str, Any]:
        text = definition.text_param("text", default="")
        if not text:
            metric_inputs = context.get("metric_inputs") or {}
            for value in metric_inputs.values():
                if isinstance(value, dict) and value.get("text"):
                    text = str(value["text"])
                    break
                if isinstance(value, str) and value:
                    text = value
                    break
        from terminator.data.es_client import create_es_client

        es = context.get("es") or create_es_client()
        known = definition.text_list_param("known_terms") + _known(context)
        checked = check_terminology(
            text,
            es,
            context["es_index"],
            known=known,
            field=definition.text_param("field", default="content"),
            tag_fields=definition.text_list_param("tag_fields") or DEFAULT_TAG_FIELDS,
            max_terms=definition.int_param("max_terms", default=_MAX_TERMS),
            max_raw=definition.int_param("max_raw", default=_MAX_RAW),
            min_keep=definition.float_param("min_keep", default=0.5),
        )
        return {"id": definition.id, **checked}
