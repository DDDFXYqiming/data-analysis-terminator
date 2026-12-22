"""Opt-in lexical review. Original text is used in memory, never as evidence."""
from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from difflib import SequenceMatcher
from fractions import Fraction
from itertools import pairwise
from math import isfinite
from sys import getsizeof
from unicodedata import normalize

from .similar_spool import DEFAULT_WORK, MAX_WORK, ROW_WINDOW

from terminator.analysis.metrics.standalone.duplicate_exact import calendar_month
from terminator.analysis.metrics.standalone.same_record_signals import display_labels
from terminator.analysis.portable.definition import NUMERIC, TEXT

MODE = "duplicate_similar_evidence"
SUMMARY = "duplicate_similar_summary"
METHOD = "duplicate_similar_method"
ADJACENT = "adjacent_edit_strict"
DISTANCE = "duplicate_similar_distance"
CHARACTERS = "unicode_codepoints"
LEGACY_BYTES = "utf8_bytes_with_character_denominator"
NORMALIZATION = "duplicate_similar_normalization"
CASEFOLD = "duplicate_similar_casefold"
INCLUDE = "duplicate_similar_include_labels"
EXCLUDE = "duplicate_similar_exclude_labels"
AUDIT_LABELS = ("distance_unit", "denominator_unit", "normalization", "casefold")
SCOPE_COUNTS = ("scope_eligible", "scope_excluded")
MIN_LENGTH = "duplicate_adjacent_min_chars"
MAX_LENGTH = "duplicate_adjacent_max_chars"
BUDGETED = "duplicate_similar_budgeted"
MEMORY = "duplicate_similar_text_kib"
WORK = "duplicate_similar_work_limit"
SPILL = "duplicate_similar_spill"
ONLY = "duplicate_similar_summary_only"
PARTITION_LIMIT = "duplicate_similar_partition_limit"
PARTITION_OFFSET = "duplicate_similar_partition_offset"
SPILL_FIELDS = ("spool_disk_bytes", "spool_cache_bytes", "uncomputed_texts", "spool_disk_limit_bytes",
                "scan_row_limit", "distinct_text_limit", "partitions_total", "partitions_completed",
                "partition_offset", "partition_returned", "partition_not_returned",
                "dimension_rows_total", "dimension_rows_returned")
BUDGET_FIELDS = ("retained_text_bytes", "work_units", "work_limit", "limited_partitions", "unlocated_limit_rows",
                 "completed_texts", "work_requested")
PARAMS = {
    BUDGETED: {"type": "boolean", "desc": "使用文本内存及比较工作预算（不使用旧每组／总条数上限）"},
    MEMORY: {"type": "integer", "desc": "预算模式估算文本内存 KiB（64–32768，默认 8192）"},
    WORK: {"type": "integer", "desc": "比较工作单位（默认 20000000；仅相似落盘可显式申请较高额度，受部署保护）"},
    DISTANCE: {"type": "enum", "options": [CHARACTERS, LEGACY_BYTES],
               "desc": "严格相邻：默认 Unicode 码点；历史兼容用 UTF-8 字节距离、仍除以较长文字的码点数"},
    NORMALIZATION: {"type": "enum", "options": ["none", "nfc"],
                    "desc": "仅相似候选使用的 Unicode 归一化；默认保留原文"},
    CASEFOLD: {"type": "boolean", "desc": "仅相似候选忽略 Unicode 大小写（先折叠再按配置 NFC）"},
    INCLUDE: {"type": "array", "itemType": "string", "desc": "仅比较这些已授权主题标签（空则不限制）"},
    EXCLUDE: {"type": "array", "itemType": "string", "desc": "不在相似候选中比较这些主题标签；不改变其他统计"},
    SPILL: {"type": "boolean", "desc": "在预算模式用受限临时盘按分区完整排序去重；不提高内存缓存"},
    ONLY: {"type": "boolean", "desc": "仅计算相似候选（需落盘和地区主题汇总，不产生旧精确统计或语义结果）"},
    PARTITION_LIMIT: {"type": "integer", "desc": "落盘分区明细最多返回 0–50000 行，0 只保留汇总，不影响比较"},
    PARTITION_OFFSET: {"type": "integer", "desc": "落盘分区明细跳过行数（从 0 开始，不影响比较）"},
    METHOD: {"type": "enum", "options": ["representative", ADJACENT], "desc": "旧组代表或稳定排序相邻的严格编辑距离"},
    MIN_LENGTH: {"type": "integer", "desc": "相邻法正文最短长度（包含，默认 12）"},
    MAX_LENGTH: {"type": "integer", "desc": "相邻法正文最长长度（包含，默认 90）"},
}
_MAX_EDIT_WORK = 50_000_000
MAX_TEXT = 512
STRING_TYPES = TEXT | {"text"}
BUCKET_LIMIT = 20_000
COUNTS = ("observed", "compared", "exact_copies", "missing_key", "short_content",
          "long_content", "comparison_omitted", "candidate_groups", "candidate_pairs", "display_omitted", *SCOPE_COUNTS)
GROUP = ("province", "grid", "theme", "month")
SUMMARY_KEYS = ("province", "theme", "month")
SUMMARY_COUNTS = ("group_count", "involved_count", "leave_one_excess", "candidate_pairs")


def enabled(params):
    return params.get(MODE) is True or params.get(SUMMARY) is True


def deployment_limits(params):
    from dataclasses import replace

    from .similar_spool import Limits

    limits = Limits.deployment()
    # Raising the authorized scan ceiling must not implicitly expand the
    # independent legacy exact path, which keeps per-group business-ID sets.
    return limits if params.get(ONLY) is True else replace(limits, scan_rows=min(limits.scan_rows, 1_000_000),
                                                          work_units=min(limits.work_units, DEFAULT_WORK))


def _scope_labels(params, key):
    values = params.get(key, [])
    if (not isinstance(values, list) or len(values) > 100
            or any(not isinstance(v, str) or _label(v) != v or v != v.strip() for v in values)
            or len(set(values)) != len(values)):
        raise ValueError("相似筛选请选择最多 100 个无重复的非空主题标签")
    return frozenset(values)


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
    spill: bool = False
    only: bool = False
    partition_limit: int = 50_000
    partition_offset: int = 0
    distance: str = CHARACTERS
    normalization: str = "none"
    casefold: bool = False
    include: frozenset[str] = frozenset()
    exclude: frozenset[str] = frozenset()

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
        spill = params.get(SPILL, False)
        if type(spill) is not bool or (spill and not budgeted):
            raise ValueError("有界落盘需开启相似比较预算模式")
        text_budget, work_budget = params.get(MEMORY, 8192), params.get(WORK, 20_000_000)
        only = params.get(ONLY, False)
        work_ceiling = (MAX_WORK if only is True else DEFAULT_WORK) if spill else 100_000_000
        if (type(text_budget) is not int or not 64 <= text_budget <= 32768
                or type(work_budget) is not int or not 1000 <= work_budget <= work_ceiling):
            raise ValueError("相似比较的文本内存或比较工作预算超出可配置范围")
        if type(only) is not bool or only and (not spill or not summarize or locations):
            raise ValueError("仅相似需启用有界落盘与地区主题汇总，不能同时显示来源定位")
        partition_limit, partition_offset = params.get(PARTITION_LIMIT, ROW_WINDOW), params.get(PARTITION_OFFSET, 0)
        if (not spill and (PARTITION_LIMIT in params or PARTITION_OFFSET in params)
                or type(partition_limit) is not int or not 0 <= partition_limit <= ROW_WINDOW
                or type(partition_offset) is not int or not 0 <= partition_offset <= 10_000_000):
            raise ValueError("分区明细窗口仅适用于有界落盘，行数 0–50000、起始跳过量 0–10000000")
        method = params.get(METHOD, "representative")
        adjacent = method == ADJACENT
        if method not in ("representative", ADJACENT) or (not adjacent and any(k in params for k in (MIN_LENGTH, MAX_LENGTH))):
            raise ValueError("请选择相邻编辑距离后再填写相邻法文字长度")
        distance = params.get(DISTANCE, CHARACTERS)
        normalization = params.get(NORMALIZATION, "none")
        casefold = params.get(CASEFOLD, False)
        include, exclude = _scope_labels(params, INCLUDE), _scope_labels(params, EXCLUDE)
        if (distance not in (CHARACTERS, LEGACY_BYTES) or normalization not in ("none", "nfc")
                or type(casefold) is not bool or include & exclude):
            raise ValueError("请选择有效相似距离、归一化及不冲突的主题筛选")
        if not adjacent and any(k in params for k in (DISTANCE, NORMALIZATION, CASEFOLD)):
            raise ValueError("距离单位与文字转换只适用于严格相邻编辑距离")
        if not (locations or summarize):
            if adjacent or budgeted or any(k in params for k in (INCLUDE, EXCLUDE)):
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
                   budgeted, text_budget * 1024, work_budget, spill, only, partition_limit, partition_offset,
                   distance, normalization, casefold, include, exclude)


def _label(value, *, numeric=False):
    from decimal import Decimal

    if numeric and type(value) in (int, float, Decimal):
        value = str(value)
    return value if (isinstance(value, str) and value.strip()
                     and value.isprintable() and len(value) <= 100) else None


class _WorkLimit(Exception):
    pass


class Review:
    def __init__(self, rules, snapshot, min_chars, *, profile=None, checkpoint=None, limits=None):
        fields = {*rules.partition, rules.content, *((rules.month,) if rules.month else ())}
        if (snapshot is None and rules.locations) or (snapshot is not None and not fields <= snapshot.schema.keys()):
            raise ValueError("固定的数据版本缺相似核对字段，未产生全量结论")
        self.rules, self.min_chars = rules, min_chars
        self.version = snapshot.version if snapshot is not None else None
        self.counts = Counter()
        self.buckets = {}
        self.partial_keys = set()
        self.retained = self.work = self.unlocated = 0
        self.checkpoint = checkpoint
        self.spool = None
        self.work_limit = rules.work_budget
        if rules.spill:
            from .similar_spool import SimilarSpool

            deployment = limits or deployment_limits({ONLY: rules.only})
            self.work_limit = min(self.work_limit, deployment.work_units)
            self.spool = SimilarSpool(profile, rules.text_budget, in_order=not (rules.summarize or rules.adjacent),
                                      limits=deployment)

    def close(self):
        if self.spool is not None:
            self.spool.close()

    def _hold(self, key, text, pos):
        if self.spool is not None:
            added = self.spool.add(key, text, pos, self.counts["observed"])
            if added is not None:
                self.counts["compared" if added else "exact_copies"] += 1
            return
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
        if self.work + units > self.work_limit:
            raise _WorkLimit
        previous = self.work
        self.work += units
        if self.checkpoint is not None and self.work // 262144 != previous // 262144:
            self.checkpoint()

    def add(self, hit, source):
        rules = self.rules
        self.counts["observed"] += 1
        if self.spool is not None:
            self.spool.limits.check_scan(self.counts["observed"])
        province, grid, theme = (_label(source.get(key), numeric=i < 2) for i, key in enumerate(rules.partition))
        month = calendar_month(source.get(rules.month)) if rules.month else None
        pos = hit.get("_source_row")
        if rules.locations and (type(pos) is not int or pos < 1):
            raise ValueError("当前记录没有固定版本内的来源行号，未产生全量结论")
        if not (province and grid and theme) or (rules.month and not month):
            self.counts["missing_key"] += 1
            return
        if theme in rules.exclude or (rules.include and theme not in rules.include):
            self.counts["scope_excluded"] += 1
            return
        self.counts["scope_eligible"] += 1
        raw = source.get(rules.content)
        text = (raw if rules.adjacent else "".join(raw.split())) if isinstance(raw, str) else ""
        if rules.casefold:
            text = text.casefold()
        if rules.normalization == "nfc":
            text = normalize("NFC", text)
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

    def _adjacent_inputs(self, left: str, right: str):
        denominator = max(len(left), len(right))
        if self.rules.distance == LEGACY_BYTES:
            return left.encode("utf-8"), right.encode("utf-8"), denominator
        return left, right, denominator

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
                a, b, denominator = self._adjacent_inputs(left, right)
                self._charge(1 + len(a) * len(b))
                value = _adjacent_above_threshold(a, b, threshold, denominator)
                if value is not None:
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

    def _spilled_partition(self, key, sample_limit):
        result = {**dict.fromkeys(SUMMARY_COUNTS, 0), "max_similarity": None}
        samples = []
        seen = 0

        def accept(left_pos, right_pos, score, starts):
            result["group_count"] += starts
            result["involved_count"] += 1 + starts
            result["candidate_pairs"] += 1
            result["leave_one_excess"] += 1
            value = float(score)
            highest = result["max_similarity"]
            result["max_similarity"] = value if highest is None else max(value, highest)
            if len(samples) < sample_limit:
                samples.append((left_pos, right_pos, value))

        with_items = self.spool.items(key)
        try:
            if self.rules.adjacent:
                previous = None
                connected = False
                threshold = Fraction(str(self.rules.threshold))
                for text, pos in with_items:
                    seen += 1
                    if previous is not None:
                        left, lp = previous
                        a, b, denominator = self._adjacent_inputs(left, text)
                        self._charge(1 + len(a) * len(b))
                        score = _adjacent_above_threshold(a, b, threshold, denominator)
                        if score is not None:
                            accept(lp, pos, score, not connected)
                            connected = True
                        else:
                            connected = False
                    previous = text, pos
            else:
                from .duplicate_groups import _can_reach_threshold

                self.spool.clear_representatives()
                threshold = self.rules.threshold
                for text, pos in with_items:
                    seen += 1
                    length = len(text)
                    counts = None
                    match = None
                    heads = self.spool.representatives()
                    try:
                        for idx, head, hp, used in heads:
                            self._charge(1 + length + len(head))
                            total = length + len(head)
                            if 2.0 * min(length, len(head)) / total < threshold:
                                continue
                            if counts is None:
                                counts = Counter(text)
                            if not _can_reach_threshold(counts, Counter(head), length, total, threshold):
                                continue
                            self._charge(length * len(head))
                            score = SequenceMatcher(None, text, head).ratio()
                            if score >= threshold:
                                match = idx, hp, used, score
                                break
                    finally:
                        heads.close()
                    if match is None:
                        self.spool.add_representative(text, pos)
                    else:
                        idx, hp, used, score = match
                        accept(hp, pos, score, not used)
                        if not used:
                            self.spool.mark_representative(idx)
        finally:
            with_items.close()
        return result, samples, seen

    def _finish_bounded(self, cluster_candidates):
        rules = self.rules
        groups, pairs, dimensions = [], [], {}
        # Queryable grid values are not public labels. Alias the whole partition,
        # so the display label cannot link the same raw grid across scopes.
        aliases = display_labels(self.buckets, frozenset()) if not self.spool else {}
        partitions = self.spool.partitions() if self.spool else (
            (key, key in self.partial_keys) for key in sorted(self.buckets))
        limited = 0
        for number, (key, already_limited) in enumerate(partitions, 1):
            if self.checkpoint is not None and number % 128 == 0:
                self.checkpoint()
            alias = f"未公开组 {number:03d}" if self.spool else aliases[key]
            if already_limited:
                result = None
            else:
                try:
                    remaining = rules.display_limit - len(pairs)
                    if self.spool:
                        result, samples, seen = self._spilled_partition(key, remaining)
                    else:
                        bucket = self.buckets[key]
                        result, samples = self._bounded_partition(bucket, cluster_candidates, remaining)
                        seen = len(bucket)
                except _WorkLimit:
                    result = None
            keys = dict(zip(GROUP, key, strict=True))
            window = "per_month" if rules.month else "combined"
            if not self.spool or rules.partition_offset < number <= rules.partition_offset + rules.partition_limit:
                groups.append({**keys, "grid": alias, "window": window,
                               "status": "partial" if result is None else "ok" if result["candidate_pairs"] else "no_match",
                               **(result if result is not None else dict.fromkeys((*SUMMARY_COUNTS, "max_similarity")))})
            if result is None:
                limited += 1
                continue
            self.counts["completed_texts"] += seen
            self.counts["candidate_groups"] += result["group_count"]
            self.counts["candidate_pairs"] += result["candidate_pairs"]
            scope = tuple(keys[k] for k in SUMMARY_KEYS)
            if self.spool and rules.summarize:
                self.spool.add_dimension(scope, (result[k] for k in (*SUMMARY_COUNTS, "max_similarity")))
            elif rules.summarize:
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
                pair = {**keys, "grid": keys["grid"] if rules.locations else alias, "similarity": score}
                if rules.locations:
                    pair.update(source_version=self.version, anchor_row=lp, candidate_row=rp)
                pairs.append(pair)
        incomplete = bool(limited or self.unlocated)
        dimensions_total = None
        if self.spool and rules.summarize and not incomplete:
            dimensions_total, entries = self.spool.dimensions()
            for province, theme, month, *measurements in entries:
                scope = (province, theme, month)
                dimensions[scope] = {
                    **dict(zip(SUMMARY_KEYS, scope, strict=True)),
                    "window": "per_month" if rules.month else "combined",
                    **dict(zip((*SUMMARY_COUNTS, "max_similarity"), measurements, strict=True)),
                }
        return self._output(pairs, {} if incomplete else dimensions, incomplete, groups, limited=limited,
                            dimensions_total=dimensions_total)

    def finish(self, cluster_candidates):
        if self.rules.budgeted:
            import sqlite3

            try:
                return self._finish_bounded(cluster_candidates)
            except sqlite3.Error as exc:
                if self.spool is not None:
                    raise self.spool.disk_error(self.counts["observed"]) from exc
                raise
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
                    a, b, denominator = self._adjacent_inputs(left, right)
                    work += len(a) * len(b)
                    if work > _MAX_EDIT_WORK:
                        counts["comparison_omitted"] += 1
                        incomplete = True
                        continue
                    score = _adjacent_above_threshold(a, b, threshold, denominator)
                    if score is None:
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

    def _output(self, pairs, summaries, incomplete, partitions=None, *, limited=0, dimensions_total=None):
        counts, rules = self.counts, self.rules
        counts["display_omitted"] = counts["candidate_pairs"] - len(pairs)
        window = "逐月" if rules.month else "当前范围内合并账期"
        note = (f"同地区、网格、脱敏主题（{window}）；比较去空白的不同文本，各候选与组内代表比较。"
                "只供人工复核，不等于同一事项或实际核减，也不与精确余量相加。")
        if rules.adjacent:
            distance_label = "UTF-8 字节距离（历史兼容）" if rules.distance == LEGACY_BYTES else "Unicode 码点距离"
            note = (f"同地区、网格、脱敏主题（{window}）；用于比较的文字码点数 {rules.minimum}–{rules.maximum} 含端点，"
                    f"去重后按文字稳定排序，只比较相邻；1－{distance_label}／较长文字的码点数，严格大于阈值，未先舍入。"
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
        if rules.include or rules.exclude:
            note += " 仅在候选比较前应用主题筛选；不改变源范围、其他指标或精确原文分组。"
        if rules.budgeted and self.work_limit < rules.work_budget:
            note += " 请求的比较额度超过部署预算，本次只使用生效额度。"
        if counts["display_omitted"]:
            note += " 证据显示已截断，不影响已观察的候选计数。"
        total = {**{key: counts[key] for key in COUNTS}, "source_version": self.version,
                 "threshold": rules.threshold, "status": "partial" if incomplete else
                 "empty" if not counts["observed"] else "ok", "window": window, "note": note,
                 "distance_unit": ("utf8_bytes" if rules.distance == LEGACY_BYTES else "unicode_codepoints")
                                  if rules.adjacent else "representative",
                 "denominator_unit": "unicode_codepoints" if rules.adjacent else "representative",
                 "normalization": rules.normalization, "casefold": rules.casefold}
        if rules.budgeted:
            total.update(retained_text_bytes=self.retained, work_units=self.work, work_limit=self.work_limit, work_requested=rules.work_budget,
                         limited_partitions=limited, unlocated_limit_rows=self.unlocated,
                         completed_texts=counts["completed_texts"])
        partition_gap = dimension_gap = 0
        if self.spool:
            total_partitions = self.spool.partitions_count
            partition_gap = total_partitions - len(partitions)
            if dimensions_total is not None:
                dimension_gap = dimensions_total - len(summaries)
            total.update(self.spool.metrics(), uncomputed_texts=counts["compared"] - counts["completed_texts"],
                         partitions_total=total_partitions, partitions_completed=total_partitions-limited,
                         partition_offset=rules.partition_offset, partition_returned=len(partitions),
                         partition_not_returned=partition_gap, dimension_rows_total=dimensions_total,
                         dimension_rows_returned=len(summaries))
            if partition_gap:
                note += " 分区明细仅为显示窗口，未显示数不等于未计算。"
            if dimension_gap:
                note += " 地区主题超过输出边界，显示行不是完整地区主题表；落盘回执仍有完整候选总数。"
            total["note"] = note
        out = {"similar_review": total, "similar_review_summary": [total]}
        if partitions is not None:
            out["similar_partition_rows"] = partitions
            out["rowset_coverage"] = {"similar_partition_rows": "limited" if incomplete or partition_gap else "complete"}
            if rules.summarize:
                out["rowset_coverage"]["similar_dimension_rows"] = (
                    "unavailable" if incomplete else "limited" if dimension_gap else "complete")
        if rules.locations:
            out["similar_evidence_rows"] = pairs
        if rules.summarize:
            out["similar_dimension_rows"] = [summaries[key] for key in sorted(summaries)]
            if not rules.locations:
                out["similar_pair_samples"] = pairs
        return out


def _adjacent_above_threshold(left: str | bytes, right: str | bytes, threshold: Fraction,
                              denominator: int | None = None) -> Fraction | None:
    """Exact strict score; byte compatibility keeps the caller's code-point denominator."""
    length = max(len(left), len(right)) if denominator is None else denominator
    # score > threshold iff d * denominator < L * (denominator - numerator).
    budget = (length * (threshold.denominator - threshold.numerator) - 1) // threshold.denominator
    if abs(len(left) - len(right)) > budget:
        return None
    prefix = 0
    common = min(len(left), len(right))
    while prefix < common and left[prefix] == right[prefix]:
        prefix += 1
    suffix = 0
    while suffix < common - prefix and left[-1 - suffix] == right[-1 - suffix]:
        suffix += 1
    left = left[prefix:len(left) - suffix]
    right = right[prefix:len(right) - suffix]
    if len(left) > len(right):
        left, right = right, left
    if not left:
        return Fraction(length - len(right), length)
    if not budget:
        return None
    # Paths within the edit budget cannot visit a cell outside |i-j| <= budget.
    # Keep just that strip, and quit when the entire reachable frontier is gone.
    unreachable = budget + 1
    start = 0
    row = list(range(min(len(right), budget) + 1))
    for i, a in enumerate(left, 1):
        first = max(0, i - budget)
        last = min(len(right), i + budget)
        current = []
        minimum = unreachable
        for j in range(first, last + 1):
            up = row[j - start] + 1 if start <= j < start + len(row) else unreachable
            diagonal = (row[j - 1 - start] + (a != right[j - 1])
                        if j and start <= j - 1 < start + len(row) else unreachable)
            west = current[-1] + 1 if current else unreachable
            value = i if not j else min(up, diagonal, west)
            minimum = min(minimum, value)
            current.append(value)
        if minimum > budget:
            return None
        start, row = first, current
    distance = row[len(right) - start]
    return Fraction(length - distance, length) if distance <= budget else None
