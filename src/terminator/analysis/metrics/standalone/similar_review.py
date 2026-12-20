"""Opt-in lexical review. Original text is used in memory, never as evidence."""
from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from difflib import SequenceMatcher
from fractions import Fraction
from itertools import pairwise
from math import isfinite
from sys import getsizeof

from terminator.analysis.metrics.standalone.duplicate_exact import calendar_month
from terminator.analysis.metrics.standalone.same_record_signals import display_labels
from terminator.analysis.portable.definition import NUMERIC, TEXT

MODE = "duplicate_similar_evidence"
SUMMARY = "duplicate_similar_summary"
METHOD = "duplicate_similar_method"
ADJACENT = "adjacent_edit_strict"
MIN_LENGTH = "duplicate_adjacent_min_chars"
MAX_LENGTH = "duplicate_adjacent_max_chars"
BUDGETED = "duplicate_similar_budgeted"
MEMORY = "duplicate_similar_text_kib"
WORK = "duplicate_similar_work_limit"
BUDGET_FIELDS = ("retained_text_bytes", "work_units", "work_limit", "limited_partitions", "unlocated_limit_rows",
                 "completed_texts")
PARAMS = {
    BUDGETED: {"type": "boolean", "desc": "使用文本内存及比较工作预算（不使用旧每组／总条数上限）"},
    MEMORY: {"type": "integer", "desc": "预算模式估算文本内存 KiB（64–32768，默认 8192）"},
    WORK: {"type": "integer", "desc": "预算模式比较工作单位（1000–100000000，默认 20000000）"},
    METHOD: {"type": "enum", "options": ["representative", ADJACENT], "desc": "旧组代表或稳定排序相邻的严格编辑距离"},
    MIN_LENGTH: {"type": "integer", "desc": "相邻法正文最短长度（包含，默认 12）"},
    MAX_LENGTH: {"type": "integer", "desc": "相邻法正文最长长度（包含，默认 90）"},
}
_MAX_EDIT_WORK = 50_000_000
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
    adjacent: bool = False
    minimum: int = 12
    maximum: int = 90
    budgeted: bool = False
    text_budget: int = 8192 * 1024
    work_budget: int = 20_000_000

    @classmethod
    def parse(cls, params, policy, data):
        locations, summarize = params.get(MODE, False), params.get(SUMMARY, False)
        if type(locations) is not bool or type(summarize) is not bool:
            raise ValueError("相似候选脱敏核对和摘要开关应为布尔值")
        budgeted = params.get(BUDGETED, False)
        if type(budgeted) is not bool or (not budgeted and any(k in params for k in (MEMORY, WORK))):
            raise ValueError("请先开启相似比较预算模式")
        if budgeted and any(k in params for k in ("similar_bucket", "similar_limit")):
            raise ValueError("预算模式不使用旧每组／总条数上限，请先清除这两项")
        text_budget, work_budget = params.get(MEMORY, 8192), params.get(WORK, 20_000_000)
        if (type(text_budget) is not int or not 64 <= text_budget <= 32768
                or type(work_budget) is not int or not 1000 <= work_budget <= 100_000_000):
            raise ValueError("相似比较的文本内存或比较工作预算超出可配置范围")
        method = params.get(METHOD, "representative")
        adjacent = method == ADJACENT
        if method not in ("representative", ADJACENT) or (not adjacent and any(k in params for k in (MIN_LENGTH, MAX_LENGTH))):
            raise ValueError("请选择相邻编辑距离后再填写相邻法文字长度")
        if not (locations or summarize):
            if adjacent or budgeted:
                raise ValueError("相邻法或预算模式需开启地区主题汇总或脱敏候选核对")
            return None
        minimum, maximum = params.get(MIN_LENGTH, 12), params.get(MAX_LENGTH, 90)
        if adjacent and (type(minimum) is not int or type(maximum) is not int or not 1 <= minimum <= maximum <= MAX_TEXT):
            raise ValueError("相邻法文字长度上下界应为 1–512，且包含端点")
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
        return cls(partition, content, month, threshold, *caps, locations, summarize, adjacent, minimum, maximum,
                   budgeted, text_budget * 1024, work_budget)


def _label(value, *, numeric=False):
    from decimal import Decimal

    if numeric and type(value) in (int, float, Decimal):
        value = str(value)
    return value if (isinstance(value, str) and value.strip()
                     and value.isprintable() and len(value) <= 100) else None


class _WorkLimit(Exception):
    pass


class Review:
    def __init__(self, rules, snapshot, min_chars):
        fields = {*rules.partition, rules.content, *((rules.month,) if rules.month else ())}
        if (snapshot is None and rules.locations) or (snapshot is not None and not fields <= snapshot.schema.keys()):
            raise ValueError("固定的数据版本缺相似核对字段，未产生全量结论")
        self.rules, self.min_chars = rules, min_chars
        self.version = snapshot.version if snapshot is not None else None
        self.counts = Counter()
        self.buckets = {}
        self.partial_keys = set()
        self.retained = self.work = self.unlocated = 0

    def _hold(self, key, text, pos):
        bucket = self.buckets.get(key)
        if bucket is not None and text is not None and text in bucket:
            self.counts["exact_copies"] += 1
            return
        if bucket is None:
            key_cost = getsizeof(key) + sum(getsizeof(k) for k in key) + 256
            if len(self.buckets) >= BUCKET_LIMIT or self.retained + key_cost > self.rules.text_budget:
                self.unlocated += 1
                self.counts["comparison_omitted"] += text is not None
                return
            self.retained += key_cost
            self.buckets[key] = bucket = {}
        if text is None:
            self.partial_keys.add(key)
            return
        # Conservative container overhead estimate; this is a retention budget, not process RSS.
        text_cost = getsizeof(text) + 160
        if self.retained + text_cost > self.rules.text_budget:
            self.partial_keys.add(key)
            self.counts["comparison_omitted"] += 1
            return
        self.retained += text_cost
        bucket[text] = pos
        self.counts["compared"] += 1

    def _charge(self, units):
        if self.work + units > self.rules.work_budget:
            raise _WorkLimit
        self.work += units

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
        text = (raw if rules.adjacent else "".join(raw.split())) if isinstance(raw, str) else ""
        minimum, maximum = (rules.minimum, rules.maximum) if rules.adjacent else (self.min_chars, MAX_TEXT)
        if not text.strip().strip("*＊") or len(text) < minimum:
            self.counts["short_content"] += 1
            return
        key = (province, grid, theme, month)
        if len(text) > maximum:
            self.counts["long_content"] += 1
            if rules.budgeted and not rules.adjacent:
                self._hold(key, None, None)
            return
        if rules.budgeted:
            self._hold(key, text, pos)
            return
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

    def _bounded_partition(self, bucket, cluster_candidates, sample_limit):
        scores, samples = {}, []
        result = {**dict.fromkeys(SUMMARY_COUNTS, 0), "max_similarity": None}
        def accepted(left_pos, right_pos, score, starts):
            result["group_count"] += starts
            result["involved_count"] += 1 + starts
            result["candidate_pairs"] += 1
            result["leave_one_excess"] += 1
            score = float(score)
            previous = result["max_similarity"]
            result["max_similarity"] = score if previous is None else max(previous, score)
            if len(samples) < sample_limit:
                samples.append((left_pos, right_pos, score))
        # Retain the original representative ordering for local positioning only.
        items = sorted(bucket.items()) if self.rules.summarize or self.rules.adjacent else bucket.items()
        if self.rules.adjacent:
            connected = False
            threshold = Fraction(str(self.rules.threshold))
            for (left, lp), (right, rp) in pairwise(items):
                self._charge(1 + len(left) * len(right))
                value = _edit_similarity(left, right)
                if value > threshold:
                    accepted(lp, rp, value, not connected)
                    connected = True
                else:
                    connected = False
        else:
            clusters = cluster_candidates(items, self.rules.threshold, charge=self._charge, scores=scores)
            for cluster in clusters:
                for i, (member, pos) in enumerate(cluster[1:]):
                    accepted(cluster[0][1], pos, scores[member], i == 0)
        return result, samples

    def _finish_bounded(self, cluster_candidates):
        rules = self.rules
        groups, pairs, dimensions = [], [], {}
        # Queryable grid values are not public labels. Alias the whole partition,
        # so the display label cannot link the same raw grid across scopes.
        aliases = display_labels(self.buckets, frozenset())
        for key, bucket in sorted(self.buckets.items()):
            if key in self.partial_keys:
                result = None
            else:
                try:
                    result, samples = self._bounded_partition(bucket, cluster_candidates, rules.display_limit - len(pairs))
                except _WorkLimit:
                    self.partial_keys.add(key)
                    result = None
            keys = dict(zip(GROUP, key, strict=True))
            window = "per_month" if rules.month else "combined"
            groups.append({**keys, "grid": aliases[key], "window": window,
                           "status": "partial" if result is None else "ok" if result["candidate_pairs"] else "no_match",
                           **(result if result is not None else dict.fromkeys((*SUMMARY_COUNTS, "max_similarity")))})
            if result is None:
                continue
            self.counts["completed_texts"] += len(bucket)
            self.counts["candidate_groups"] += result["group_count"]
            self.counts["candidate_pairs"] += result["candidate_pairs"]
            scope = tuple(keys[k] for k in SUMMARY_KEYS)
            summary = dimensions.setdefault(scope, {
                **dict(zip(SUMMARY_KEYS, scope, strict=True)), "window": window,
                **dict.fromkeys(SUMMARY_COUNTS, 0), "max_similarity": None,
            })
            for name in SUMMARY_COUNTS:
                summary[name] += result[name]
            value = result["max_similarity"]
            if value is not None and (summary["max_similarity"] is None or value > summary["max_similarity"]):
                summary["max_similarity"] = value
            for lp, rp, score in samples:
                pair = {**keys, "grid": keys["grid"] if rules.locations else aliases[key], "similarity": score}
                if rules.locations:
                    pair.update(source_version=self.version, anchor_row=lp, candidate_row=rp)
                pairs.append(pair)
        incomplete = bool(self.partial_keys or self.unlocated)
        return self._output(pairs, {} if incomplete else dimensions, incomplete, groups)

    def finish(self, cluster_candidates):
        if self.rules.budgeted:
            return self._finish_bounded(cluster_candidates)
        pairs, summaries = [], {}
        counts, rules = self.counts, self.rules
        incomplete = bool(counts["comparison_omitted"] or (counts["long_content"] and not rules.adjacent))
        buckets = sorted(self.buckets.items()) if rules.summarize or rules.adjacent else self.buckets.items()
        work = 0
        threshold = Fraction(str(rules.threshold))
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
            if rules.adjacent:
                connected = False
                for (left, left_pos), (right, right_pos) in pairwise(sorted(bucket.items())):
                    work += len(left) * len(right)
                    if work > _MAX_EDIT_WORK:
                        counts["comparison_omitted"] += 1
                        incomplete = True
                        continue
                    score = _edit_similarity(left, right)
                    if score <= threshold:
                        connected = False
                        continue
                    counts["candidate_groups"] += not connected
                    counts["candidate_pairs"] += 1
                    if summary is not None:
                        summary["group_count"] += not connected
                        summary["involved_count"] += 1 if connected else 2
                        summary["leave_one_excess"] += 1
                        summary["candidate_pairs"] += 1
                        prev = summary["max_similarity"]
                        summary["max_similarity"] = float(score) if prev is None else max(prev, float(score))
                    connected = True
                    if len(pairs) < rules.display_limit:
                        pair = {**dict(zip(GROUP, key, strict=True)), "similarity": float(score)}
                        if rules.locations:
                            pair.update(source_version=self.version, anchor_row=left_pos, candidate_row=right_pos)
                        pairs.append(pair)
                continue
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
        if incomplete and rules.adjacent:
            summaries.clear()
        return self._output(pairs, summaries, incomplete)

    def _output(self, pairs, summaries, incomplete, partitions=None):
        counts, rules = self.counts, self.rules
        counts["display_omitted"] = counts["candidate_pairs"] - len(pairs)
        window = "逐月" if rules.month else "当前范围内合并账期"
        note = (f"同地区、网格、脱敏主题（{window}）；比较去空白的不同文本，各候选与组内代表比较。"
                "只供人工复核，不等于同一事项或实际核减，也不与精确余量相加。")
        if rules.adjacent:
            note = (f"同地区、网格、脱敏主题（{window}）；原文字数 {rules.minimum}–{rules.maximum} 含端点，"
                    "去重后按文字稳定排序，只比较相邻；1－编辑距离／较长长度严格大于阈值，未先舍入。"
                    "仅为候选，不等于实际核减，也不与精确余量相加。")
        if incomplete:
            note += " 有记录未参加比较；只报告已观察的候选，不能作为全量结论。"
        if rules.summarize and incomplete:
            note += " 分组全量汇总留空。"
        if rules.summarize:
            note += (" 涉及数仅计不同正文；相连的通过对计为一组。" if rules.adjacent
                     else " 涉及数仅计不同代表；候选对是各代表与其组内代表的比较。")
        if rules.summarize and not rules.locations:
            note += " 评分样例无原记录定位。"
        if rules.budgeted:
            note += (" 只计已完成的分区；partial 分区的数值留空。样例预算不影响统计。"
                     " 分区汇总仅显示本次分区代号，不可用作跨期关联键。")
        if counts["display_omitted"]:
            note += " 证据显示已截断，不影响已观察的候选计数。"
        total = {**{key: counts[key] for key in COUNTS}, "source_version": self.version,
                 "threshold": rules.threshold, "status": "partial" if incomplete else
                 "empty" if not counts["observed"] else "ok", "window": window, "note": note}
        if rules.budgeted:
            total.update(retained_text_bytes=self.retained, work_units=self.work, work_limit=rules.work_budget,
                         limited_partitions=len(self.partial_keys), unlocated_limit_rows=self.unlocated,
                         completed_texts=counts["completed_texts"])
        out = {"similar_review": total, "similar_review_summary": [total]}
        if partitions is not None:
            out["similar_partition_rows"] = partitions
            out["rowset_coverage"] = {"similar_partition_rows": "limited" if incomplete else "complete"}
            if rules.summarize:
                out["rowset_coverage"]["similar_dimension_rows"] = "unavailable" if incomplete else "complete"
        if rules.locations:
            out["similar_evidence_rows"] = pairs
        if rules.summarize:
            out["similar_dimension_rows"] = [summaries[key] for key in sorted(summaries)]
            if not rules.locations:
                out["similar_pair_samples"] = pairs
        return out


def _edit_similarity(left: str, right: str) -> Fraction:
    """Only the ordinary insertion/deletion/substitution distance of business text."""
    row = list(range(len(right) + 1))
    for i, a in enumerate(left, 1):
        current = [i]
        for j, b in enumerate(right, 1):
            current.append(min(current[-1] + 1, row[j] + 1, row[j - 1] + (a != b)))
        row = current
    length = max(len(left), len(right))
    return Fraction(length - row[-1], length)
