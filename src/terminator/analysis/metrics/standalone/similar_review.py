"""Opt-in lexical review. Original text is used in memory, never as evidence."""
from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from difflib import SequenceMatcher
from math import isfinite

from terminator.analysis.metrics.standalone.duplicate_exact import calendar_month
from terminator.analysis.portable.definition import NUMERIC, TEXT

MODE = "duplicate_similar_evidence"
SUMMARY = "duplicate_similar_summary"
MAX_TEXT = 512
STRING_TYPES = TEXT | {"text"}
BUCKET_LIMIT = 20_000
COUNTS = ("observed", "compared", "exact_copies", "missing_key", "short_content",
          "long_content", "comparison_omitted", "candidate_groups", "candidate_pairs", "display_omitted")
GROUP = ("province", "grid", "theme", "month")
SUMMARY_KEYS = ("province", "theme", "month")
SUMMARY_COUNTS = ("group_count", "involved_count", "leave_one_excess", "candidate_pairs")


def enabled(params):
    return params.get(MODE) is True or params.get(SUMMARY) is True


@dataclass(frozen=True)
class Rules:
    partition: tuple[str, str, str]
    content: str
    month: str | None
    threshold: float
    bucket_limit: int
    total_limit: int
    display_limit: int
    locations: bool
    summarize: bool

    @classmethod
    def parse(cls, params, policy, data):
        locations, summarize = params.get(MODE, False), params.get(SUMMARY, False)
        if type(locations) is not bool or type(summarize) is not bool:
            raise ValueError("相似候选脱敏核对和摘要开关应为布尔值")
        if not (locations or summarize):
            return None
        from terminator.data.source import local

        if locations and not local(data):
            raise ValueError("相似候选脱敏定位只支持有版本内行号的本地 DuckDB；ES 请使用分组汇总")
        if params.get("scope", "default") != "default":
            raise ValueError("相似候选只在当前授权范围内核对")
        types = data.get("field_types") or {}
        partition = tuple(params.get(key, default) for key, default in
                          (("province_field", "region"), ("grid_field", "entity_id"), ("theme_field", "topic")))
        content = params.get("content_field", "content")
        order = params.get("record_field", "record_id")
        if any(not isinstance(field, str) or not field for field in (*partition, content, order)):
            raise ValueError("请选择有效的地区、网格、主题及正文列")
        if (len(set((*partition, content))) != 4 or order in partition
                or types.get(content) not in STRING_TYPES
                or any(types.get(field) not in STRING_TYPES | NUMERIC for field in partition[:2])
                or types.get(partition[2]) not in STRING_TYPES):
            raise ValueError("请选择独立的地区、网格、脱敏主题和文本正文，不能把工单号用作分组")
        month = (params.get("duplicate_month_field") or params.get("time_field", "created_at")
                 if policy.window == "per_month" else None)
        if month is not None and (not isinstance(month, str) or month not in types or month in (*partition, content, order)):
            raise ValueError("逐月核对时请选择独立的已声明月份或创建时间列")
        threshold = params.get("similarity_threshold", .9)
        if type(threshold) not in (int, float) or not isfinite(threshold) or not 0 <= threshold <= 1:
            raise ValueError("相似度阈值应在 0 至 1 之间")
        caps = (params.get("similar_bucket", 40), params.get("similar_limit", 20_000), params.get("top_size", 30))
        for cap, (low, high) in zip(caps, ((2, 100), (2, 40_000), (1, 1_000)), strict=True):
            if type(cap) is not int or not low <= cap <= high:
                raise ValueError(f"脱敏核对的每组／总比较量／展示上限须在 {low} 至 {high}（当前项）")
        return cls(partition, content, month, threshold, *caps, locations, summarize)


def _label(value, *, numeric=False):
    from decimal import Decimal

    if numeric and type(value) in (int, float, Decimal):
        value = str(value)
    return value if (isinstance(value, str) and value.strip()
                     and value.isprintable() and len(value) <= 100) else None


class Review:
    def __init__(self, rules, snapshot, min_chars):
        fields = {*rules.partition, rules.content, *((rules.month,) if rules.month else ())}
        if (snapshot is None and rules.locations) or (snapshot is not None and not fields <= snapshot.schema.keys()):
            raise ValueError("固定的数据版本缺相似核对字段，未产生全量结论")
        self.rules, self.min_chars = rules, min_chars
        self.version = snapshot.version if snapshot is not None else None
        self.counts = Counter()
        self.buckets = {}

    def add(self, hit, source):
        rules = self.rules
        self.counts["observed"] += 1
        province, grid, theme = (_label(source.get(key), numeric=i < 2) for i, key in enumerate(rules.partition))
        month = calendar_month(source.get(rules.month)) if rules.month else None
        pos = hit.get("_source_row")
        if rules.locations and (type(pos) is not int or pos < 1):
            raise ValueError("当前记录没有固定版本内的来源行号，未产生全量结论")
        if not (province and grid and theme) or (rules.month and not month):
            self.counts["missing_key"] += 1
            return
        raw = source.get(rules.content)
        text = "".join(raw.split()) if isinstance(raw, str) else ""
        if not text.strip("*＊") or len(text) < self.min_chars:
            self.counts["short_content"] += 1
            return
        if len(text) > MAX_TEXT:
            self.counts["long_content"] += 1
            return
        key = (province, grid, theme, month)
        bucket = self.buckets.get(key)
        if bucket is not None and text in bucket:
            self.counts["exact_copies"] += 1
            return
        if (self.counts["compared"] >= rules.total_limit
                or (bucket is None and len(self.buckets) >= BUCKET_LIMIT)
                or (bucket is not None and len(bucket) >= rules.bucket_limit)):
            self.counts["comparison_omitted"] += 1
            return
        if bucket is None:
            self.buckets[key] = bucket = {}
        bucket[text] = pos
        self.counts["compared"] += 1

    def finish(self, cluster_candidates):
        pairs, summaries = [], {}
        counts, rules = self.counts, self.rules
        incomplete = bool(counts["comparison_omitted"] or counts["long_content"])
        buckets = sorted(self.buckets.items()) if rules.summarize else self.buckets.items()
        for key, bucket in buckets:
            if len(bucket) < 2 and not rules.summarize:
                continue
            province, _, theme, month = key
            summary_key = province, theme, month
            summary = summaries.setdefault(summary_key, {
                **dict(zip(SUMMARY_KEYS, summary_key, strict=True)),
                "window": "per_month" if rules.month else "combined",
                **dict.fromkeys(SUMMARY_COUNTS, 0), "max_similarity": None,
            }) if rules.summarize and not incomplete else None
            # Stable grouping for portable source scans; the legacy local evidence keeps its order.
            items = sorted(bucket.items()) if rules.summarize else bucket.items()
            for cluster in cluster_candidates(items, rules.threshold):
                if len(cluster) < 2:
                    continue
                excess = len(cluster) - 1
                counts["candidate_groups"] += 1
                counts["candidate_pairs"] += excess
                if summary is not None:
                    summary["group_count"] += 1
                    summary["involved_count"] += len(cluster)
                    summary["leave_one_excess"] += excess
                    summary["candidate_pairs"] += excess
                head, head_pos = cluster[0]
                for member, pos in cluster[1:]:
                    if summary is None and len(pairs) >= rules.display_limit:
                        break
                    score = SequenceMatcher(None, member, head).ratio()
                    if summary is not None:
                        previous = summary["max_similarity"]
                        summary["max_similarity"] = score if previous is None else max(previous, score)
                    if len(pairs) < rules.display_limit:
                        pair = {**dict(zip(GROUP, key, strict=True)), "similarity": score}
                        if rules.locations:
                            pair.update(source_version=self.version, anchor_row=head_pos, candidate_row=pos)
                        pairs.append(pair)
        counts["display_omitted"] = counts["candidate_pairs"] - len(pairs)
        window = "逐月" if rules.month else "当前范围内合并账期"
        note = (f"同地区、网格、脱敏主题（{window}）；比较去空白的不同文本，各候选与组内代表比较。"
                "只供人工复核，不等于同一事项或实际核减，也不与精确余量相加。")
        if incomplete:
            note += " 有记录未参加比较；只报告已观察的候选，不能作为全量结论。"
        if rules.summarize and incomplete:
            note += " 分组全量汇总留空。"
        if rules.summarize:
            note += " 涉及数仅计不同代表；候选对是各代表与其组内代表的比较。"
        if rules.summarize and not rules.locations:
            note += " 评分样例无原记录定位。"
        if counts["display_omitted"]:
            note += " 证据显示已截断，不影响已观察的候选计数。"
        total = {**{key: counts[key] for key in COUNTS}, "source_version": self.version,
                 "threshold": rules.threshold, "status": "partial" if incomplete else
                 "empty" if not counts["observed"] else "ok", "window": window, "note": note}
        out = {"similar_review": total, "similar_review_summary": [total]}
        if rules.locations:
            out["similar_evidence_rows"] = pairs
        if rules.summarize:
            out["similar_dimension_rows"] = [summaries[key] for key in sorted(summaries)]
            if not rules.locations:
                out["similar_pair_samples"] = pairs
        return out
