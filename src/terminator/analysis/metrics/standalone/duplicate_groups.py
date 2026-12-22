from __future__ import annotations

import json
import re
from collections import Counter, defaultdict
from typing import Any

from terminator.analysis.metrics.standalone import duplicate_intake as intake
from terminator.analysis.metrics.standalone._record_scan import RecordCollector, label_map, scan_query
from terminator.analysis.metrics.standalone.top_topics import _meanings
from terminator.analysis.metrics.standalone.duplicate_exact import (
    ATTRIBUTION, DIAGNOSTICS, ExactPolicy, ExactRows, calendar_month, diagnostic_collector, diagnostic_fields, scalar, timestamp,
)
from terminator.analysis.metrics.standalone import same_record_signals as joint_signals
from terminator.analysis.metrics.standalone.similar_review import (
    MODE, ONLY, PARAMS as SIMILAR_PARAMS, SUMMARY, Review, Rules, enabled as similarity_enabled,
)
from terminator.config.schema import MetricDefinition
from terminator.llm_client import get_llm_client
from terminator.logger import get_logger

_EXACT_FIELDS = ("content_field", "grid_field", "theme_field", "object_field",
                 "province_field", "time_field", "record_field", "duplicate_month_field")


def shared_exact_stores(jobs, stack):
    """Allocate one ordered raw-key store for exactly equivalent exact/joint readers.

    The executor calls this only inside one pinned, exact, authorized scan.
    There is no sharing through requests, cache, snapshots, or scratch paths.
    The ordinary exact result owns the writes (including its ordered metadata);
    joint only reads this store and computes its own signals on reduction.
    """
    cohorts = defaultdict(list)
    for job in jobs:
        p = job.definition.params
        if (job.definition.module != "duplicate_groups" or p.get(ATTRIBUTION) is not True
                or p.get(DIAGNOSTICS) is True or intake.enabled(p) or similarity_enabled(p)
                or p.get("scope", "default") != "default" or job.definition.inputs):
            continue
        try:
            policy = ExactPolicy.parse(p)
            fields = tuple(p.get(k) for k in _EXACT_FIELDS)
            fallback = p.get("fallback_objects") or []
            if (not policy.raw or policy.window != "combined"
                    or any(not isinstance(f, str) or not f for f in fields)
                    or not isinstance(fallback, list) or any(not isinstance(f, str) for f in fallback)):
                continue
            scope = job.record_scope
            source_identity = id(job.context.get("data_profile")), id(job.context.get("es")), id(job.context.get("snapshot"))
            reader = (tuple(job.body["_source"]), json.dumps({k: v for k, v in job.body.items() if k != "_source"},
                      ensure_ascii=False, separators=(",", ":")), (scope.where, scope.timezone) if scope else None)
            key = (source_identity, reader, policy, fields, frozenset(fallback))
            joint = joint_signals.enabled(p, joint_signals.DUPLICATE_MODE, joint_signals.DUPLICATE_PARAMS)
            cohorts[key].append((job.definition.id, joint))
        except (KeyError, TypeError, ValueError):
            # Ordinary validation still runs; a non-identical configuration never shares.
            continue
    leases = {}
    for cohort in cohorts.values():
        writer = next((mid for mid, joint in cohort if not joint), None)
        if writer is None or not any(joint for _, joint in cohort):
            continue
        store = ExactRows()
        stack.callback(store.close)
        leases.update((mid, (store, mid == writer)) for mid, _ in cohort)
    return leases


_UUID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", re.IGNORECASE)


def _clean(text: str) -> str:
    return " ".join(_UUID.sub("", str(text or "")).split())


def _can_reach_threshold(counts, head_counts, length, total, threshold):
    if len(counts) > len(head_counts):
        counts, head_counts = head_counts, counts
        length = total - length
    possible = length
    for ch, n in counts.items():
        available = head_counts.get(ch, 0)
        if n > available:
            possible -= n - available
            if 2.0 * possible / total < threshold:
                return False
    return True


def _cluster_candidates(items, threshold: float, *, charge=None, scores=None):
    """Keep the original greedy first-match order and exact SequenceMatcher decisions."""
    from difflib import SequenceMatcher

    # Cache at most 64 cluster heads per candidate bucket; drop all caches before the next bucket.
    groups = []
    for item in items:
        text = item[0]
        length = len(text)
        counts = None
        placed = False
        for index, group in enumerate(groups):
            members, head_counts, matcher = group
            head = members[0][0]
            if charge is not None:
                charge(1 + length + len(head))
            if text == head:
                # Exact text already has its own evidence; retain the old duplicate branch.
                break
            total = length + len(head)
            if 2.0 * min(length, len(head)) / total < threshold:
                continue
            if counts is None:
                counts = Counter(text)
            if head_counts is None:
                head_counts = Counter(head)
                if index < 64:
                    group[1] = head_counts
            if not _can_reach_threshold(counts, head_counts, length, total, threshold):
                continue
            if charge is not None:
                charge(length * len(head))
            if matcher is None:
                matcher = SequenceMatcher(None, "", head)
                if index < 64:
                    group[2] = matcher
            matcher.set_seq1(text)
            score = matcher.ratio()
            if score >= threshold:
                if scores is not None:
                    scores[text] = score
                members.append(item)
                placed = True
                break
        if not placed:
            groups.append([[item], counts if len(groups) < 64 else None, None])
    return [group[0] for group in groups]


logger = get_logger()


def exact_joint_rows(groups, minimum, signals, public_regions, public_themes, observed, eligible):
    province, theme = defaultdict(Counter), defaultdict(Counter)
    for group in groups:
        region = next(iter(group.provinces)) or None
        counts = province[region]
        periods = group.month_counts
        if len(periods.keys() - {""}) >= 2:
            counts["cross_month_rows"] += group.count
        elif periods[""]:
            counts["cross_month_unknown"] += 1
        orders = group.orders - {""}
        if len(orders) >= 2:
            counts["multiple_order_groups"] += 1
        elif "" in group.orders:
            counts["order_unknown"] += 1
        counts["month_unknown"] += periods[""]
        counts["monthly_leave_one"] += sum(n-1 for period,n in periods.items() if period and n>=minimum)
        for (label, _), n in group.attribution.items():
            target = theme[region, label or None]
            target["involved"] += n
            target["fragment_hits"] += n if group.signals[0] else 0
            target["short_hits"] += n if group.signals[1] else 0
        if len(theme) > joint_signals.MAX_SCOPE_GROUPS:
            raise ValueError("同记录交叉分组超出上限，未生成部分汇总")
    regions=joint_signals.display_labels((region or None for region in observed),public_regions)
    themes=joint_signals.display_labels((label for _,label in theme),public_themes)
    return (
        [{"province":regions.get(region or None), "observed":observed[region], "eligible":eligible[region],
         "cross_month_rows":None if not eligible[region] or c["cross_month_unknown"] else c["cross_month_rows"],
         "multiple_order_groups":None if not eligible[region] or c["order_unknown"] else c["multiple_order_groups"],
         "monthly_leave_one":None if not eligible[region] or c["month_unknown"] else c["monthly_leave_one"],
         **{key:c[key] for key in ("cross_month_unknown","order_unknown","month_unknown")}}
         for region in sorted(observed) for c in (province[region or None],)],
        [{"province":regions.get(region),"theme":themes.get(label),"involved":c["involved"],
          "fragment_hits":c["fragment_hits"] if signals[0] is not None else None,
          "short_hits":c["short_hits"] if signals[1] is not None else None}
         for (region,label),c in sorted(theme.items(),key=lambda item:tuple(k or "" for k in item[0]))],
    )


class Module:
    module = "duplicate_groups"
    PARAM_SCHEMA = {
        **intake.PARAMS,
        DIAGNOSTICS: {"type": "boolean", "desc": "精确分组诊断（只发布脱敏分层与计数）"},
        **SIMILAR_PARAMS,
        "content_field": {"type": "string", "desc": "正文匹配字段", "fieldType": "any"},
        "province_field": {"type": "string", "desc": "省份字段", "fieldType": "not_datetime"},
        "time_field": {"type": "string", "desc": "创建时间字段（不同创建时刻及归月）", "fieldType": "datetime"},
        "record_field": {"type": "string", "desc": "工单编号字段", "fieldType": "not_datetime"},
        "object_field": {"type": "string", "desc": "业务对象字段", "fieldType": "not_datetime"},
        **joint_signals.DUPLICATE_PARAMS,
        ATTRIBUTION: {"type": "boolean", "desc": "精确原文分组采用稳定主题众数，并按逐记录发布主题计数"},
        "duplicate_key": {"type": "enum", "options": ["legacy_grid_normalized", "province_grid_raw"], "desc": "精确分组口径"},
        "duplicate_window": {"type": "enum", "options": ["combined", "per_month"], "desc": "重复分组的统计窗口"},
        "duplicate_blank_keys": {"type": "enum", "options": ["exclude", "group"], "desc": "空省份或网格"},
        "duplicate_min_repeats": {"type": "integer", "desc": "一个组至少有多少条记录"},
        "duplicate_month_field": {"type": "string", "desc": "月份字段，留空按创建时间字段归月", "fieldType": "any"},
        "unit_text": {"type": "string", "desc": "计量单位"},
        "region_header": {"type": "string", "desc": "地区表头"},
        "theme_top_n": {"type": "integer", "desc": "显示前多少个主题"},
        "scope": {"type": "enum", "options": ["default", "all"], "desc": "上游数据范围"},
        "reason_prompt": {"type": "string", "desc": "重复原因提示词",
                          "formOmit": "原有模型解释保留，仅正式生成时使用。"},

        "fallback_labels": {"type": "array", "itemType": "string", "desc": "兜底主题"},
        "fallback_objects": {"type": "array", "itemType": "string", "desc": "兜底对象"},
        "grid_field": {"type": "string", "desc": "分组实体字段"},
        "meaning_prompt": {"type": "string", "desc": "主题释义提示词（正式运行时生成）"},
        "min_chars": {"type": "integer", "desc": "最短正文长度"},
        MODE: {"type": "boolean", "desc": "脱敏核对相似候选（本地版本）"},
        SUMMARY: {"type": "boolean", "desc": "按地区与主题汇总相似候选（支持旧 ES）"},
        "similar_bucket": {"type": "integer", "desc": "每组相似文本上限"},
        "similar_limit": {"type": "integer", "desc": "相似文本总量上限"},
        "similarity_threshold": {"type": "number", "desc": "相似度阈值"},
        "theme_field": {"type": "string", "desc": "主题字段"},
        "top_size": {"type": "integer", "desc": "重复明细展示条数"},
    }
    PARAM_KEYS = (
        *intake.PARAMS,
        DIAGNOSTICS,
        *SIMILAR_PARAMS,
        *joint_signals.DUPLICATE_PARAMS,
        ATTRIBUTION,
        "duplicate_key",
        "duplicate_window",
        "duplicate_blank_keys",
        "duplicate_min_repeats",
        "duplicate_month_field",
        "scope",
        "unit_text",
        "record_field",
        "time_field",
        "region_header",
        "content_field",
        "fallback_labels",
        "fallback_objects",
        "grid_field",
        "meaning_prompt",
        "min_chars",
        "reason_prompt",
        "object_field",
        "province_field",
        MODE,
        SUMMARY,
        "similar_bucket",
        "similar_limit",
        "similarity_threshold",
        "theme_field",
        "theme_top_n",
        "top_size",
    )

    def build_query(self, definition: MetricDefinition, context: dict[str, Any]) -> dict[str, Any]:
        params = {**definition.params, "inputs": definition.inputs}
        if diagnostic_fields(params, context.get("data_profile") or {}) is not None:
            ExactPolicy.parse(params)
        intake.Rules.parse(params, context.get("data_profile") or {})
        return scan_query(context, self.scan_fields(definition))

    def requires_exact_scan(self, definition: MetricDefinition) -> bool:
        return (definition.params.get(SUMMARY) is True or definition.params.get(ATTRIBUTION) is True
                or definition.params.get(DIAGNOSTICS) is True or intake.enabled(definition.params))

    def required_scan_field(self, definition: MetricDefinition) -> str:
        return definition.text_param("content_field", default="content")

    def scan_fields(self, definition: MetricDefinition) -> list[str]:
        if definition.params.get(ONLY) is True:
            fields = [definition.text_param(key, default=default) for key, default in (
                ("province_field", "region"), ("grid_field", "entity_id"), ("theme_field", "topic"),
                ("content_field", "content"),
            )]
            if definition.params.get("duplicate_window") == "per_month":
                fields.append(definition.text_param("duplicate_month_field") or
                              definition.text_param("time_field", default="created_at"))
            return fields
        if fields := diagnostic_fields(definition.params):
            return list(fields)
        if intake.enabled(definition.params):
            return [definition.params[key] for key in intake.INPUTS]
        fields = [
            definition.text_param("content_field", default="content"),
            definition.text_param("grid_field", default="entity_id"),
            definition.text_param("theme_field", default="topic"),
            definition.text_param("object_field", default="object"),
            definition.text_param("province_field", default="region"),
            definition.text_param("time_field", default="created_at"),
            definition.text_param("record_field", default="record_id"),
        ]
        if definition.params.get("duplicate_window") == "per_month" or definition.params.get(ATTRIBUTION) is True:
            month = definition.text_param("duplicate_month_field")
            if month and month not in fields:
                fields.append(month)
        return fields

    def normalize(self, definition: MetricDefinition, response: dict[str, Any], context: dict[str, Any]) -> dict[str, Any]:
        return self.normalize_pages(definition, [response["hits"]["hits"]], context)

    def normalize_pages(self, definition: MetricDefinition, pages, context: dict[str, Any]) -> dict[str, Any]:
        collector = self.record_collector(definition, context)
        measure = context.get("_scan_measure")
        with collector:
            if measure is None:
                for page in pages:
                    collector.consume(page)
                return collector.finish()
            for page in pages:
                measure("consume", collector.consume, page)
            return measure("finish", collector.finish)

    def record_collector(self, definition: MetricDefinition, context: dict[str, Any]) -> RecordCollector:
        params = definition.params
        fields = diagnostic_fields({**params, "inputs": definition.inputs}, context.get("data_profile") or {})
        if fields is not None:
            return diagnostic_collector(definition, fields)
        mode = intake.Rules.parse({**params, "inputs": definition.inputs}, context.get("data_profile") or {})
        if mode is not None:
            audit = intake.Audit(mode, profile=context.get("profile_path"), max_rows=context.get("_intake_scan_rows"))
            return RecordCollector(audit.consume, lambda: audit.finish(definition.id), audit.close)
        content_field = str(params.get("content_field", "content"))
        grid_field = str(params.get("grid_field", "entity_id"))
        theme_field = str(params.get("theme_field", "topic"))
        object_field = str(params.get("object_field", "object"))
        province_field = str(params.get("province_field", "region"))
        fallback_labels = set(params.get("fallback_labels") or [])
        fallback_objects = set(params.get("fallback_objects") or [])
        policy = ExactPolicy.parse(params)
        joint_enabled=joint_signals.enabled(params,joint_signals.DUPLICATE_MODE,joint_signals.DUPLICATE_PARAMS)
        if joint_enabled and (not policy.attribution or policy.window != "combined"):
            raise ValueError("同组交叉仅用于本方案全期精确正文组，并须开启逐记录归因")
        joint=joint_signals.check_terms(params,"duplicate_joint_") if joint_enabled else None
        joint_regions=joint_signals.allowed_labels(params,"duplicate_joint_public_regions") if joint_enabled else ()
        joint_themes=joint_signals.allowed_labels(params,"duplicate_joint_public_themes") if joint_enabled else ()
        min_chars = policy.min_chars
        rules = Rules.parse(params, policy, context.get("data_profile") or {})
        if rules and rules.only:
            if policy.attribution or joint_enabled:
                raise ValueError("仅相似不会计算旧精确统计或归因；请使用独立的指标")
            review = Review(rules, context.get("snapshot"), min_chars, profile=context.get("profile_path"),
                            checkpoint=context.get("_scan_checkpoint"), limits=context.get("_review_spill_limits"))

            def consume_only(page):
                for hit in page:
                    review.add(hit, hit.get("_source") or {})

            def finish_only():
                result = review.finish(_cluster_candidates)
                meta = result["similar_review"]
                return {**result, "id": definition.id, "sample_size": meta["observed"],
                        "similar_group_count": None if meta["status"] == "partial" else meta["candidate_groups"],
                        "legacy_result_status": {"exact": "not_computed", "semantic": "not_computed",
                                                 "similarity": "not_computed", "meaning": "not_computed"}}

            return RecordCollector(consume_only, finish_only, review.close)
        exclusions: Counter[str] = Counter()
        theme_buckets: dict[tuple, list[list[Any]]] = {}
        bucket_cap = int(params.get("similar_bucket", 40))
        similar_budget = int(params.get("similar_limit", 400000))
        kept = 0
        shared_exact = context.get("_scan_exact_store")
        exact, writes_exact = shared_exact if shared_exact else (ExactRows(), True)

        def close_exact():
            if shared_exact is None:
                exact.close()

        semantic: dict[tuple, dict[str, Any]] = {}
        theme_totals: Counter[str] = Counter()
        theme_provinces: dict[str, Counter[str]] = defaultdict(Counter)
        time_field = definition.text_param("time_field", default="created_at")
        record_field = definition.text_param("record_field", default="record_id")
        month_field = definition.text_param("duplicate_month_field") or time_field
        if policy.attribution:
            bindings = _EXACT_FIELDS
            fields = (content_field, grid_field, theme_field, object_field, province_field,
                      time_field, record_field, month_field)
            types = (context.get("data_profile") or {}).get("field_types") or {}
            if (any(not isinstance(params.get(key), str) or not params[key].strip() for key in bindings)
                    or len(set(fields)) != len(fields)
                    or types.get(content_field) not in {"string", "keyword", "text"}
                    or any(types.get(f) not in {"string", "keyword", "integer", "long"}
                           for f in (grid_field, theme_field, object_field, province_field))
                    or any(f not in types for f in fields)):
                close_exact()
                raise ValueError("逐记录归因须配置互不相同的正文、脱敏分类、区域网格、记录号、创建时间和账期字段")
        try:
            review = Review(rules, context.get("snapshot"), min_chars, profile=context.get("profile_path"),
                            checkpoint=context.get("_scan_checkpoint") if rules.spill else None,
                            limits=context.get("_review_spill_limits")) if rules else None
        except BaseException:
            close_exact()
            raise
        province_totals: Counter[str] = Counter()
        province_eligible: Counter[str] = Counter()
        as_text = scalar if policy.raw else lambda value: str(value or "")
        total = 0

        def consume(page):
            nonlocal kept, total
            batch = []
            for hit in page:
                src = hit.get("_source") or {}
                total += 1
                if review:
                    review.add(hit, src)
                raw = as_text(src.get(content_field))
                # Joint mode is explicitly combined raw equality. It publishes
                # no legacy normalized sample or positional/day evidence.
                content = "" if joint is not None else "".join(raw.split())
                grid = as_text(src.get(grid_field))
                province = as_text(src.get(province_field))
                if policy.raw and not province.strip():
                    province = ""
                day = "" if joint is not None else as_text(src.get(time_field))[:10]
                month = calendar_month(src.get(month_field)) if policy.window == "per_month" else ""
                order = as_text(src.get(record_field))
                if policy.raw and not order.strip():
                    order = ""
                theme = str(src.get(theme_field) or "")
                obj = str(src.get(object_field) or "")
                fallback_object = obj in fallback_objects
                if review:
                    obj = ""
                if theme and joint is None:
                    theme_totals[theme] += 1
                    if province:
                        theme_provinces[theme][province] += 1
                if province or policy.raw:
                    province_totals[province] += 1
                excluded, key = policy.bind(raw, content, province, grid, month)
                if key is None:
                    exclusions[excluded] += 1
                else:
                    if policy.raw:
                        province_eligible[province] += 1
                    if writes_exact:
                        created = timestamp(src.get(time_field)) if policy.raw and joint is None else ""
                        actual_period = calendar_month(src.get(month_field)) if policy.attribution else ""
                        batch.append((*key, total, province, day, order, created, theme, obj, fallback_object, actual_period))
                # Similar and semantic candidates remain separate from exact counts.
                # The new policy never mixes independent province/month scopes.
                scoped = policy.raw or policy.window == "per_month"
                permitted = key is not None or not scoped
                window_key = ((province if policy.raw else ""), month) if scoped else ()
                if not (review or policy.attribution) and permitted and len(content) >= min_chars and content and theme and kept < similar_budget:
                    tkey = (*window_key, grid, theme)
                    bucket = theme_buckets.get(tkey)
                    if bucket is None:
                        if len(theme_buckets) < 20000:
                            theme_buckets[tkey] = [[content, province, order, obj]]
                            kept += 1
                    elif len(bucket) < bucket_cap:
                        bucket.append([content, province, order, obj])
                        kept += 1
                if joint is None and not review and (not policy.attribution or obj.strip()) and permitted and theme and theme not in fallback_labels and obj not in fallback_objects:
                    skey = (*window_key, grid, theme, obj)
                    bucket = semantic.get(skey)
                    if bucket is None:
                        semantic[skey] = {
                            "count": 1,
                            "provinces": {province},
                            "dates": {day},
                            "sample": "" if review or policy.attribution else content[:160],
                        }
                    else:
                        bucket["count"] += 1
                        bucket["provinces"].add(province)
                        bucket["dates"].add(day)
            if writes_exact:
                exact.add_page(batch)

        def finish():
            state = {
                "details": (exact.finish(policy.minimum, policy.attribution, joint) if shared_exact is None
                            else exact.finish(policy.minimum, policy.attribution, joint, release=False)),
                "policy": policy,
                "exclusions": exclusions,
                "semantic": semantic,
                "total": total,
                "buckets": theme_buckets,
                "similar_review": review,
                "theme_totals": theme_totals,
                "theme_provinces": theme_provinces,
                "province_totals": province_totals,
                "province_eligible": province_eligible,
            }
            if joint is not None:
                province_rows, theme_rows = exact_joint_rows(
                    state["details"], policy.minimum, joint, joint_regions, joint_themes, province_totals, province_eligible)
                return {"id":definition.id, "exact_joint_province_rows":province_rows, "exact_joint_theme_rows":theme_rows,
                        "rowset_coverage":{"exact_joint_province_rows":"complete","exact_joint_theme_rows":"complete"}}
            result = self._build(definition, state, context)
            return self.complete_preview(definition, result, context)

        def close():
            try:
                close_exact()
            finally:
                if review is not None:
                    review.close()

        return RecordCollector(consume, finish, close)

    def _build(
        self,
        definition: MetricDefinition,
        state: dict[str, Any],
        context: dict[str, Any],
    ) -> dict[str, Any]:
        params = definition.params
        kinds = label_map(context, "duplicate_types")
        reasons = label_map(context, "duplicate_reasons")
        judgements = label_map(context, "duplicate_judgements")
        top_size = int(params.get("top_size", 30))
        rows = []
        review = state["similar_review"]
        policy = state["policy"]
        for group in state["details"]:
            count, theme, obj, grid = group.count, group.theme, group.business_object, group.grid
            clean = sorted(name for name in group.provinces if name)
            days = sorted(day for day in group.days if day)
            rows.append(
                {
                    "type": str(kinds.get("exact") or "exact"),
                    "type_id": "exact",
                    "reason": str(reasons.get("exact") or ""),
                    "judgement": str(judgements.get("same_day") or "")
                    if len(days) <= 1
                    else (str(judgements["cross_day"]) % len(days) if judgements.get("cross_day") else ""),
                    "theme": theme,
                    "business_object": obj,
                    "grid": grid,
                    "count": count,
                    "reducible": count - 1,
                    "order_count": len(group.orders - {""}) if policy.raw else len(group.orders),
                    **({"time_count": len(group.times - {""}), "province": next(iter(group.provinces))} if policy.raw else {}),
                    **({"month": group.month} if policy.window == "per_month" else {}),
                    "provinces": "、".join(clean),
                    "sample": "" if review or policy.attribution else group.sample,
                }
            )
        for key, bucket in state["semantic"].items():
            _, theme, obj = key[-3:]
            if bucket["count"] < 2:
                continue
            clean = sorted(name for name in bucket["provinces"] if name)
            days = sorted(day for day in bucket["dates"] if day)
            rows.append(
                {
                    "type": str(kinds.get("semantic") or "semantic"),
                    "type_id": "semantic",
                    "reason": str(reasons.get("semantic") or ""),
                    "judgement": str(judgements.get("same_day") or "")
                    if len(days) <= 1
                    else (str(judgements["cross_day"]) % len(days) if judgements.get("cross_day") else ""),
                    "theme": theme,
                    "business_object": obj,
                    "count": bucket["count"],
                    "reducible": bucket["count"] - 1,
                    "order_count": bucket["count"],
                    **({"month": key[1]} if policy.window == "per_month" else {}),
                    "provinces": "、".join(clean),
                    "sample": bucket["sample"],
                }
            )
        similar_rows, similar_province = self._similar(state["buckets"], params, kinds, reasons)
        similar_province_rows = []
        for province, stat in similar_province.items():
            province_total = int((state.get("province_totals") or {}).get(province, 0))
            similar_province_rows.append({
                "province": province,
                "group_count": stat["group_count"],
                "count": stat["count"],
                "reducible": stat["reducible"],
                "max_group_count": stat["max_group_count"],
                "max_group_grid": stat["max_group_grid"],
                "total": province_total,
                "share_pct": round(stat["count"] / province_total * 100, 2) if province_total else 0,
            })
        similar_province_rows.sort(key=lambda row: (-row["reducible"], -row["count"], row["province"]))
        rows.sort(key=lambda row: (-row["reducible"], -row["count"]))
        summary: dict[tuple, dict[str, Any]] = {}
        for row in rows:
            key = (row["type_id"], row["theme"], row["business_object"], row["judgement"])
            bucket = summary.setdefault(
                key,
                {
                    "type": row["type"],
                    "type_id": row["type_id"],
                    "reason": row["reason"],
                    "judgement": row["judgement"],
                    "theme": row["theme"],
                    "business_object": row["business_object"],
                    "group_count": 0,
                    "count": 0,
                    "reducible": 0,
                    "provinces": [],
                    "sample": row.get("sample", ""),
                },
            )
            bucket["group_count"] += 1
            bucket["count"] += row["count"]
            bucket["reducible"] += row["reducible"]
            bucket["provinces"] = sorted(set(bucket["provinces"]) | set(filter(None, row["provinces"].split("、"))))
        theme_limit = max(0, definition.int_param("theme_top_n", default=15))
        theme_rows, group_rows = self._theme_rows(rows, state, params)
        display_theme_rows = [row for row in theme_rows if row["fallback"] == "否" and row["theme"]]
        fallback_theme_rows = [row for row in theme_rows if row["fallback"] == "是"]
        actions = label_map(context, "duplicate_actions")
        fallback_action = dict(actions.get("default") or {})
        summary_rows = []
        for bucket in summary.values():
            bucket["provinces"] = "、".join(bucket["provinces"])
            matched = dict(actions.get(str(bucket.get("type_id"))) or fallback_action)
            bucket["action"] = str(matched.get("action") or "")
            bucket["basis"] = str(matched.get("basis") or "")
            summary_rows.append(bucket)
        summary_rows.sort(key=lambda row: (-row["reducible"], -row["group_count"]))
        exact_reducible = sum(row["reducible"] for row in rows if row["type_id"] == "exact")
        fallback_labels = set(params.get("fallback_labels") or [])
        province_theme: dict[str, Counter[str]] = defaultdict(Counter)
        province_theme_reducible: dict[str, Counter[str]] = defaultdict(Counter)
        province_theme_groups: dict[str, Counter[str]] = defaultdict(Counter)
        province_samples: dict[tuple[str, str], str] = {}
        province_groups: Counter[str] = Counter()
        province_counts: Counter[str] = Counter()
        province_reducible: Counter[str] = Counter()
        province_max: dict[str, tuple[int, str]] = {}
        # Keep the legacy theme counters untouched. The new lead excludes both
        # fallback labels and objects, but the province total includes them.
        eligible_themes: dict[str, Counter[str]] = defaultdict(Counter)
        attribution_counts = Counter()
        unmatched_by_region = Counter()
        evidence = []
        group_sizes: dict[tuple[str, str], list[int]] = defaultdict(list)
        for group_number, group in enumerate(state["details"], 1):
            if policy.attribution:
                evidence.append({
                    "group_id": f"组-{group_number:05d}", "province": next(iter(group.provinces)),
                    "month": group.month or None, "group_theme": group.theme or None,
                    "involved_rows": group.count, "leave_one_excess": group.count - 1,
                    "distinct_created": len(group.times - {""}), "distinct_months": len(group.periods - {""}),
                    "distinct_orders": len(group.orders - {""}),
                })
            if not group.theme and not policy.raw:
                continue
            for province, involved in group.provinces.items():
                if not province and not policy.raw:
                    continue
                if group.theme:
                    province_theme[province][group.theme] += involved
                    province_theme_reducible[province][group.theme] += group.count - 1
                    province_theme_groups[province][group.theme] += 1
                    province_samples.setdefault((province, group.theme), "" if review or policy.attribution else group.sample)
                if policy.attribution:
                    matched = Counter()
                    for (theme, fallback), n in group.attribution.items():
                        ok = bool(theme.strip() and theme not in fallback_labels and not fallback)
                        attribution_counts[province, group.month or "", theme, ok] += n
                        if ok:
                            matched[theme] += n
                        else:
                            unmatched_by_region[province] += n
                    for theme, n in matched.items():
                        eligible_themes[province][theme] += n
                        sizes = group_sizes[province, theme]
                        sizes.append(n)
                        sizes.sort(reverse=True)
                        del sizes[3:]
                elif policy.raw and group.theme.strip() and group.theme not in fallback_labels and not group.fallback_object:
                    eligible_themes[province][group.theme] += involved
                    sizes = group_sizes[(province, group.theme)]
                    sizes.append(involved)
                    sizes.sort(reverse=True)
                    del sizes[3:]
                province_groups[province] += 1
                province_counts[province] += involved
                province_reducible[province] += group.count - 1
                best = province_max.get(province)
                if best is None or group.count > best[0]:
                    province_max[province] = (group.count, group.grid)
        province_rows = []
        fallback_provinces: list[str] = []
        for province, province_total in (state.get("province_totals") or {}).items():
            counter = province_theme.get(province) or Counter()
            usable = Counter({key: value for key, value in counter.items() if key not in fallback_labels})
            if not usable:
                fallback_provinces.append(province)
                continue
            theme, repeated = max(usable.items(), key=lambda item: (item[1], item[0]))
            province_rows.append({
                "province": province,
                "theme": theme,
                "theme_label": theme,
                "meaning": "",
                "count": repeated,
                "group_count": province_theme_groups[province].get(theme, 0),
                "reducible": province_theme_reducible[province].get(theme, 0),
                "max_group_count": province_max.get(province, (0, ""))[0],
                "max_group_grid": province_max.get(province, (0, ""))[1],
                "total": province_total,
                "share_pct": round(repeated / province_total * 100, 2) if province_total else 0,
                "reason": str(reasons.get("exact") or ""),
                "example": _clean(province_samples.get((province, theme), "")),
            })
        province_rows.sort(key=lambda row: (-row["count"], row["province"]))
        province_summary_rows = []
        for province, province_total in (state.get("province_totals") or {}).items():
            if not province_groups.get(province):
                continue
            involved = province_counts.get(province, 0)
            province_summary_rows.append({
                "province": province,
                "group_count": province_groups.get(province, 0),
                "count": involved,
                "reducible": province_reducible.get(province, 0),
                "max_group_count": province_max.get(province, (0, ""))[0],
                "max_group_grid": province_max.get(province, (0, ""))[1],
                "total": province_total,
                "share_pct": round(involved / province_total * 100, 2) if province_total else 0,
            })
        province_summary_rows.sort(key=lambda row: (-row["reducible"], -row["count"], row["province"]))
        province_overview_rows = []
        if policy.raw:
            meanings = (context.get("data_profile") or {}).get("theme_meanings") or {}
            for province, total in state["province_totals"].items():
                eligible = state["province_eligible"][province]
                # An excluded anonymous region is not evidence of a reporting province.
                if not province and not eligible:
                    continue
                groups, involved = province_groups[province], province_counts[province]
                leads = eligible_themes.get(province)
                theme = max(leads, key=lambda name: (leads[name], name)) if leads else None
                lead_count = leads[theme] if theme is not None else None
                status = ("has_theme" if theme is not None else "no_valid_theme" if groups
                          else "no_duplicates" if eligible else "not_evaluable")
                province_overview_rows.append({
                    "province": province,
                    "province_total_rows": total,
                    "province_eligible_rows": eligible,
                    "province_group_count": groups if eligible else None,
                    "province_duplicate_rows": involved if eligible else None,
                    "province_excess_rows": province_reducible[province] if eligible else None,
                    "province_share_pct": round(involved / total * 100, 2) if eligible else None,
                    "top_theme": theme,
                    "top_theme_rows": lead_count,
                    "top_theme_share_pct": round(lead_count / involved * 100, 2) if lead_count is not None else None,
                    "top_theme_province_share_pct": round(lead_count / total * 100, 2) if lead_count is not None else None,
                    "top_theme_meaning": (str(meanings.get(theme) or "") or None) if theme is not None else None,
                    # Group sizes are sufficient anonymized evidence; no text, grid or IDs.
                    "top_theme_evidence": ("、".join(f"{size}条" for size in group_sizes[(province, theme)])
                                           if theme is not None else None),
                    "status": status,
                    "status_label": {
                        "has_theme": "有首位有效主题", "no_valid_theme": "检出重复，但没有非兜底有效主题",
                        "no_duplicates": "有上报，按当前规则未检出重复", "not_evaluable": "有上报，但没有可参与判定的记录",
                    }[status],
                })
            province_overview_rows.sort(key=lambda row: (
                row["province_duplicate_rows"] is None, -(row["province_duplicate_rows"] or 0), row["province"],
            ))
        semantic_reducible = sum(row["reducible"] for row in rows if row["type_id"] == "semantic")
        sample_size = state["total"]
        exact_rows = [row for row in rows if row["type_id"] == "exact"]
        excluded = sum(state["exclusions"].values())
        totals = {
            "all_rows": sample_size, "eligible_rows": sample_size - excluded, "excluded_rows": excluded,
            "groups": len(exact_rows), "involved_rows": sum(row["count"] for row in exact_rows),
            "leave_one_excess": exact_reducible,
            **({
                "distinct_orders": len(set().union(*(g.orders for g in state["details"])) - {""}),
                "distinct_created_times": len(set().union(*(g.times for g in state["details"])) - {""}),
            } if policy.raw else {}),
        }
        if policy.attribution:
            for row in province_overview_rows:
                amount = row["province_duplicate_rows"]
                missed = unmatched_by_region[row["province"]] if amount is not None else None
                row.update(unmatched_duplicate_rows=missed,
                           unmatched_duplicate_pct=round(missed / amount * 100, 2) if amount else None)
        reviewed = review.finish(_cluster_candidates) if review else {}
        if review:
            reviewed["rowset_coverage"] = {**reviewed.get("rowset_coverage", {}),
                                           "similar_rows": "unavailable", "similar_province_rows": "unavailable"}
            reviewed["legacy_result_status"] = {
                "semantic": "not_computed", "similarity": "not_computed", "meaning": "not_computed",
            }
            for row in (*theme_rows, *display_theme_rows, *province_rows):
                row["meaning"] = None
        return {
            **reviewed,
            **({
                "exact_attribution_rows": [
                    {"province": province, "month": month or None, "theme": theme or None,
                     "state": "matched" if matched else "unmatched", "involved_rows": n}
                    for (province, month, theme, matched), n in sorted(attribution_counts.items())
                ],
                "exact_attribution_groups": evidence[:top_size],
                "exact_attribution_group_omitted": max(0, len(evidence) - top_size),
                "rowset_coverage": {**reviewed.get("rowset_coverage", {}),
                                    "exact_attribution_rows": "complete",
                                    "exact_attribution_groups": "limited" if len(evidence) > top_size else "complete"},
            } if policy.attribution else {}),
            "exact_rules": {"key": policy.key, "window": policy.window, "blanks": policy.blanks,
                            "minimum": policy.minimum, "min_chars": policy.min_chars,
                            "rows_limit": top_size, "province_additive": policy.raw},
            "exact_totals": totals,
            "exact_exclusion_rows": [{"reason": reason, "count": count} for reason, count in sorted(state["exclusions"].items())],
            "exact_rows": exact_rows[:top_size],
            "id": definition.id,
            "rows": rows[:top_size],
            "summary_rows": summary_rows[:top_size],
            "exact_summary_rows": [row for row in summary_rows if row["type_id"] == "exact"][:top_size],
            "similar_rows": similar_rows[:top_size],
            "similar_group_count": (None if reviewed["similar_review"]["status"] == "partial" else
                                    reviewed["similar_review"]["candidate_groups"]) if review else len(similar_rows),
            "similar_reducible": None if review else sum(row["reducible"] for row in similar_rows),
            "similarity_threshold": float(params.get("similarity_threshold", 0.9)),
            "group_count": sum(1 for row in rows if row["type_id"] == "exact"),
            "semantic_group_count": None if review else sum(1 for row in rows if row["type_id"] == "semantic"),
            "exact_reducible": exact_reducible,
            "semantic_reducible": None if review else semantic_reducible,
            "semantic_covered": None if review else semantic_reducible + sum(1 for row in rows if row["type_id"] == "semantic"),
            "reduction_pct": round(exact_reducible / sample_size * 100, 2) if sample_size else 0,
            "sample_size": sample_size,
            "province_rows": province_rows,
            "province_count": len(province_rows),
            "province_summary_rows": province_summary_rows,
            "province_overview_rows": province_overview_rows,
            "province_summary_count": len(province_summary_rows),
            "province_group_total": sum(row["group_count"] for row in province_summary_rows),
            "province_reducible_total": sum(row["reducible"] for row in province_summary_rows),
            "province_max_group_count": max((row["max_group_count"] for row in province_summary_rows), default=0),
            "similar_province_rows": similar_province_rows,
            "similar_province_count": None if review else len(similar_province_rows),
            "fallback_provinces": fallback_provinces,
            "fallback_count": len(fallback_provinces),
            "province_repeat_total": sum(row["count"] for row in province_rows),
            "province_top": province_rows[0] if province_rows else {},
            "theme_rows": theme_rows[: theme_limit],
            "display_theme_rows": display_theme_rows[: theme_limit],
            "all_theme_rows": sorted(theme_rows, key=lambda row: (row["fallback"] == "是", -row["count"], -row["group_count"], row["theme"])),
            "group_rows": group_rows,
            "theme_count": len(display_theme_rows),
            "total_theme_count": len(theme_rows),
            "fallback_theme_count": len(fallback_theme_rows),
            "fallback_covered_count": sum(row["count"] for row in fallback_theme_rows),
            "fallback_reducible": sum(row["reducible"] for row in fallback_theme_rows),
            "covered_count": sum(row["count"] for row in rows if row["type_id"] == "exact"),
            "reducible": exact_reducible,
            "min_repeat": policy.minimum,
            "theme_display": theme_limit,
        }

    def complete_preview(self, definition, result, context):
        if result.get(DIAGNOSTICS) is True:
            return result
        if result.get("similar_review") is not None or result.get(intake.MODE) is True:
            return result
        themes = sorted(result["all_theme_rows"], key=lambda row: (-row["count"], -row["group_count"], row["theme"]))
        prompt = "" if context.get("skip_llm") else str(definition.params.get("meaning_prompt") or "")
        meanings = _meanings(prompt, themes, (context.get("data_profile") or {}).get("theme_meanings"))
        for name in ("theme_rows", "display_theme_rows", "all_theme_rows"):
            for row in result[name]:
                row["meaning"] = meanings.get(row["theme"], "")
        province_rows = result["province_rows"]
        for row in province_rows:
            theme = row["theme"]
            row["meaning"] = str(meanings.get(theme) or "")
            row["theme_label"] = f"{theme}：{meanings[theme]}" if meanings.get(theme) else theme
        reason_prompt = definition.text_param("reason_prompt")
        llm = get_llm_client() if reason_prompt and province_rows and not context.get("skip_llm") else None
        if llm and llm.is_available:
            payload = [
                {"province": row["province"], "theme": row["theme"], "meaning": row["meaning"],
                 "count": row["count"], "group_count": row["group_count"], "example": row["example"]}
                for row in province_rows
            ]
            try:
                text = llm.chat(reason_prompt.replace("{payload}", json.dumps(payload, ensure_ascii=False)))
                generated = {}
                for line in text.replace("｜", "|").splitlines():
                    cells = [cell.strip() for cell in line.strip().strip("|").split("|")]
                    if len(cells) >= 2 and cells[1] and cells[0] not in {definition.text_param("region_header", default="区域"), "---"} and "---" not in cells[1]:
                        generated[cells[0]] = cells[1]
                for row in province_rows:
                    if generated.get(row["province"]):
                        row["reason"] = generated[row["province"]]
            except Exception as exc:
                logger.warning("duplicate reason LLM failed: %s", exc)
        result["province_top"] = province_rows[0] if province_rows else {}
        return result

    def _theme_rows(self, rows, state, params):
        unit = str(params.get("unit_text", "条"))
        fallback_labels = set(params.get("fallback_labels") or [])
        grouped: dict[str, list[dict[str, Any]]] = defaultdict(list)
        for row in rows:
            if row["type_id"] == "exact":
                grouped[row["theme"]].append(row)
        theme_rows = []
        group_rows = []
        for theme, groups in grouped.items():
            groups.sort(key=lambda row: (-row["count"], row["sample"]))
            total = int(state["theme_totals"].get(theme, 0))
            count = sum(row["count"] for row in groups)
            reducible = sum(row["reducible"] for row in groups)
            provinces = sorted({name for row in groups for name in row["provinces"].split("、") if name})
            top_provinces = [
                f"%s（%s{unit}）" % (name, "{:,}".format(value))
                for name, value in state["theme_provinces"].get(theme, Counter()).most_common(5)
            ]
            theme_rows.append({
                "theme": theme,
                "business_object": groups[0].get("business_object", ""),
                "count": count,
                "group_count": len(groups),
                "reducible": reducible,
                "theme_count": total,
                "share_pct": round(count / total * 100, 2) if total else 0,
                "repeat_pct": round(reducible / count * 100, 2) if count else 0,
                "repeat_times": max(row["count"] for row in groups),
                "province_count": len(provinces),
                "provinces": "、".join(provinces),
                "top_provinces": "、".join(top_provinces),
                "sample": groups[0]["sample"],
                "fallback": "是" if theme in fallback_labels else "否",
            })
            for row in groups:
                group_rows.append({
                    "theme": theme,
                    "grid": row.get("grid", ""),
                    "province": row["provinces"],
                    "count": row["count"],
                    "reducible": row["reducible"],
                    "sample": row["sample"],
                })
        theme_rows.sort(key=lambda row: (-row["count"], -row["group_count"], row["theme"]))
        order = {row["theme"]: index for index, row in enumerate(theme_rows)}
        group_rows.sort(key=lambda row: (row["theme"] in fallback_labels, order[row["theme"]], -row["count"]))
        return theme_rows, group_rows

    def _similar(
        self,
        theme_buckets: dict[tuple, list[list[Any]]],
        params: dict[str, Any],
        kinds: dict[str, Any],
        reasons: dict[str, Any],
    ) -> tuple[list[dict[str, Any]], dict[str, dict[str, Any]]]:
        from difflib import SequenceMatcher

        threshold = float(params.get("similarity_threshold", 0.9))
        result = []
        province_stats: dict[str, dict[str, Any]] = {}
        for key, items in theme_buckets.items():
            grid, theme = key[-2:]
            if len(items) < 2:
                continue
            clusters = _cluster_candidates(items, threshold)
            for cluster in clusters:
                if len(cluster) < 2:
                    continue
                members = Counter(str(member[1]) for member in cluster if str(member[1]))
                provinces = sorted(members)
                for province, value in members.items():
                    stat = province_stats.setdefault(
                        province,
                        {"group_count": 0, "count": 0, "reducible": 0, "max_group_count": 0, "max_group_grid": ""},
                    )
                    stat["group_count"] += 1
                    stat["count"] += value
                    stat["reducible"] += max(value - 1, 0)
                    if value > stat["max_group_count"]:
                        stat["max_group_count"] = value
                        stat["max_group_grid"] = str(grid)
                score = min(
                    SequenceMatcher(None, cluster[0][0], member[0]).ratio() for member in cluster[1:]
                )
                result.append(
                    {
                        "type": str(kinds.get("similar") or "similar"),
                        "type_id": "similar",
                        "reason": str(reasons["similar"]) % threshold if reasons.get("similar") else "",
                        "theme": theme,
                        "business_object": str(cluster[0][3]),
                        "count": len(cluster),
                        "group_count": 1,
                        "reducible": len(cluster) - 1,
                        "order_count": len({str(member[2]) for member in cluster}),
                        "similarity": round(score, 3),
                        "grid": grid,
                        **({"month": key[1]} if len(key) > 2 and key[1] else {}),
                        "provinces": "、".join(provinces),
                        "sample": cluster[0][0][:160],
                    }
                )
        result.sort(key=lambda row: (-row["reducible"], -row["similarity"]))
        return result, province_stats
