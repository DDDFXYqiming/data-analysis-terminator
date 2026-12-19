"""Exact scoring counts and redacted topic evidence, using column-quality rules."""
from __future__ import annotations

from collections import Counter, defaultdict
from dataclasses import dataclass
from decimal import Decimal

from terminator.analysis.metrics.standalone.contributions import docs, numeric
from terminator.analysis.portable.definition import NUMERIC, TEXT
from terminator.data.link_sources import primary_query, snapshot_rows

MODE = ("quality_score_field", "quality_score_topic_field", "quality_score_cutoff")
PARAMS = {
    "quality_score_field": docs("string", "评分原始列"),
    "quality_score_topic_field": docs("string", "评分证据所属主题列"),
    "quality_score_cutoff": docs("number", "严格低于此值才是低评分"),
    "quality_score_limit": docs("integer", "每组结果行及证据的展示上限，默认 200"),
}
COUNT_KEYS = ("total", "valid", "low", "blank", "format_error", "out_of_range", "unknown")
LABELS = {
    "blank": "原评分未填", "format_error": "原评分无法解析", "out_of_range": "原评分超出规则范围",
    "unknown": "已转换空值，无法区分原始未填或解析失败", "low": "低于设定阈值",
}


@dataclass(frozen=True)
class Setup:
    score: str
    topic: str
    cutoff: Decimal
    rule: tuple
    limit: int


def enabled(params: dict) -> bool:
    return any(params.get(k) is not None for k in MODE)


def configuration(params, rules):
    from terminator.analysis.metrics.standalone.quality_columns import _number

    score, topic = params.get("quality_score_field"), params.get("quality_score_topic_field")
    cutoff = _number(params.get("quality_score_cutoff"))
    if (params.get("quality_source", "primary") != "primary" or params.get("scope", "default") != "default"):
        raise ValueError("低评分主题只对当前主表和已授权报告范围核对")
    if not isinstance(score, str) or not isinstance(topic, str) or not topic.strip() or topic == score:
        raise ValueError("请分别指定评分原始列及独立的主题字段")
    if set(rules) != {score} or rules[score][0] not in ("number", "integer"):
        raise ValueError("按主题核对时只为所选评分列设置一条数值或整数规则")
    rule = rules[score]
    if rule[1] is None or rule[2] is None or cutoff is None or not rule[1] <= cutoff <= rule[2]:
        raise ValueError("请设置合法评分上下界；低评分阈值须在此范围内")
    limit = params.get("quality_score_limit", 200)
    if type(limit) is not int or not 1 <= limit <= 1000:
        raise ValueError("主题与证据展示上限须为 1–1000")
    return Setup(score, topic, cutoff, rule, limit)


def _summary(counts):
    valid, low = counts["valid"], counts["low"]
    return {**{name: counts[name] for name in COUNT_KEYS},
            "low_pct": numeric(Decimal(low) * 100 / valid) if valid else None}


def _topic(raw):
    if not isinstance(raw, str):
        return None
    clean = raw.strip()
    return clean if clean and len(clean) <= 100 and clean.isprintable() else None


def analyze(setup, context):
    from terminator.analysis.metrics.standalone.quality_columns import _number, check_value

    snapshot = context.get("snapshot")
    base = {"lowScoreReview": True, "sourceVersion": snapshot.version if snapshot else None,
            "scoreCutoff": numeric(setup.cutoff)}
    empty = {"scoreSummary": [], "scoreGroups": [], "scoreEvidence": [], "scoreExceptionRows": [],
             "truncatedRowSets": []}
    if snapshot is None:
        return {**base, **empty, "status":"missing_source", "scope":"主表没有可核对版本，不能判断低评分"}
    query = primary_query(context)
    if setup.score not in query.types or setup.topic not in query.types:
        raise ValueError("只能核对当前方案已声明的评分与主题列")
    if not {setup.score, setup.topic} <= snapshot.schema.keys():
        return {**base, **empty, "status":"missing_columns", "scope":"当前主表版本缺评分或主题列，未做核对"}
    kind = snapshot.schema[setup.score]
    if kind not in NUMERIC | TEXT or snapshot.schema[setup.topic] not in TEXT:
        raise ValueError("评分须是原始文本或已转换的数值；主题须为文本")
    by_topic = defaultdict(Counter)
    counts = Counter()
    evidence, invalid = [], []
    for pos, row in snapshot_rows(snapshot, [setup.score, setup.topic], query):
        raw, topic = row[setup.score], _topic(row[setup.topic])
        local = by_topic[topic]
        state = check_value(raw, setup.rule, kind in TEXT)
        for current in (counts, local):
            current["total"] += 1
            current[state] += 1
        if state == "valid" and _number(raw) < setup.cutoff:
            counts["low"] += 1
            local["low"] += 1
            state = "low"
            if len(evidence) < setup.limit:
                evidence.append({"topic": topic, "sourceRow": pos, "state": state, "reason": LABELS[state]})
        elif state != "valid" and len(invalid) < setup.limit:
            invalid.append({"topic": topic, "sourceRow": pos, "state": state, "reason": LABELS[state]})
    topics = sorted(by_topic.items(), key=lambda item: (-item[1]["low"], item[0] is None, item[0] or ""))
    summary = _summary(counts)
    trimmed = [name for name, n in (("scoreEvidence", counts["low"]),
        ("scoreExceptionRows", counts["total"] - counts["valid"]), ("scoreGroups", len(topics))) if n > setup.limit]
    note = f"各列表最多展示 {setup.limit} 行，汇总未截断。" if trimmed else ""
    return {**base, **summary,
            "status": "ok" if counts["total"] else "empty",
            "scope": (f"主表 v{snapshot.version} · 严格低于 {setup.cutoff} 才计低评分。"
                      "分母是当前范围内有效评分；未填、解析错、越界与已转换空值不参与分母。"
                      "只显示主题及版本内行号，不显示原评分或正文。" + note),
            "scoreSummary": [{**summary,"sourceVersion":snapshot.version,"scoreCutoff":numeric(setup.cutoff)}],
            "scoreGroups": [{"topic": topic, "topicLabel": topic or "（缺主题）", **_summary(stats)}
                            for topic, stats in topics[:setup.limit]],
            "scoreEvidence": evidence, "scoreExceptionRows": invalid,
            "truncatedRowSets": trimmed}
