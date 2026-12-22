from __future__ import annotations

import json
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from time import monotonic
from contextlib import ExitStack, closing, nullcontext
from dataclasses import dataclass, replace
from types import SimpleNamespace
from typing import Any

from elasticsearch import Elasticsearch

from terminator.analysis.metrics._llm_usage import metric_uses_llm
from terminator.analysis.metrics._protocol import MetricModule
from terminator.analysis.metrics._query_plan import (
    is_standalone,
    required_definitions,
)
from terminator.analysis.metrics._registry import metric_module
from terminator.analysis.portable import legacy_scope, runtime
from terminator.analysis.portable.derived import check_inputs
from terminator.analysis.metrics.result_contract import validate_links
from terminator.analysis.portable.query import Query, bind
from terminator.config.schema import MetricDefinition
from terminator.data.source import local
from terminator.data.es_client import IncompleteSearch, check_search_result, exact_hit_count, scroll_pages
from terminator.data.es_snapshot import PageBudget, PointInTime
from terminator.logger import get_logger
from terminator.progress import ProgressCallback, PreviewCancelled, emit

logger = get_logger()


@dataclass(frozen=True)
class _Request:
    definition: MetricDefinition
    module: MetricModule
    context: dict[str, Any]
    body: dict[str, Any] | None
    standalone: bool
    scroll: bool
    analysis: Query | None = None
    record_scope: Query | None = None
    local_legacy: bool = False
    local_scope: legacy_scope.LocalScope | None = None


def _request(definition: MetricDefinition, context: dict[str, Any]) -> _Request:
    metric_context = dict(context)
    explicit_history = definition.module == "history_compare" and (
        "history_items" in definition.params or "history_evidence_source" in definition.params)
    if definition.params.get("scope") == "all" and not explicit_history:
        metric_context["query"] = {"match_all": {}}
    module = metric_module(definition.module)
    record_scan_allowed = getattr(module, "record_scan_allowed", None)
    if record_scan_allowed is not None and not record_scan_allowed(definition, metric_context):
        return _Request(definition, module, metric_context, None, False, False)
    is_local = local(context.get("data_profile") or {})
    if is_local:
        runtime.local_support(definition.module, definition.inputs, module)
        bound_scope = legacy_scope.bind_scope(definition, context)
        if bound_scope is not None:
            return _Request(definition, module, metric_context, None, False, False, local_scope=bound_scope)
        legacy_plan = runtime.local_adapter_plan(definition, context)
        if legacy_plan is not None:
            return _Request(definition, module, metric_context, None, False, False, legacy_plan, local_legacy=True)
    if hasattr(module, "build_analysis"):
        spec = runtime.build_analysis(module, definition, metric_context)
        if spec is not None:
            query = bind(spec, context, preserve_measure_values=getattr(module, "EXACT_RESULT_VALUES", False))
            return _Request(definition, module, metric_context, None, False, False, query)
    if is_local and hasattr(module, "record_collector"):
        fields = module.scan_fields(definition)
        record_query = getattr(module, "record_query", None)
        scope = (record_query(definition, metric_context) if record_query is not None
                 else runtime.record_scope(module, definition, context))
        return _Request(definition, module, metric_context, {"_source": fields}, True, True, record_scope=scope)
    query = module.build_query(definition, metric_context)
    if query is not None and (context.get("data_profile") or {}).get("row_filters"):
        raise ValueError("此方案含行级限制，旧版查询不能绕过限制，请使用通用聚合")
    if is_local and query is not None:
        raise ValueError(f"模块「{definition.module}」当前参数需要 Elasticsearch，本地方案只能使用已提供的上游结果")
    if query is None:
        return _Request(definition, module, metric_context, None, False, False)
    body = dict(query)
    scroll = bool(body.pop("__scroll__", False))
    standalone = scroll or is_standalone(body)
    body.pop("__standalone__", None)
    body.setdefault("track_total_hits", True)
    return _Request(definition, module, metric_context, body, standalone, scroll)


def _scroll(es: Elasticsearch, index: str, body: dict[str, Any], snapshot=None) -> dict[str, Any]:
    source = snapshot.pages(body) if snapshot else scroll_pages(es, index, body)
    with closing(source) as pages:
        result = next(pages)
        for page in pages:
            result["hits"]["hits"].extend(page["hits"]["hits"])
        return result


def _intake_reader(req):
    if req.record_scope is not None or req.definition.module != "duplicate_groups" or not req.scroll:
        return False
    from .standalone.duplicate_intake import enabled

    return enabled(req.definition.params)


def _intake_settings(context):
    from terminator.config.settings import get_settings

    return context.get("_metric_settings") or get_settings()


def _legacy_intake_selector(index):
    # Standalone, deployment-configured native scans already accepted local
    # index selectors. This is not a fallback from a failed PIT or an alias probe.
    return isinstance(index, str) and (
        index == "_all" or (
            any(c in index for c in "*?,")
            and all(index.split(","))
            and not any(c in ":/\\" or c.isspace() for c in index)
        )
    )


# These consumers read explicit, flat projections and do not mutate page input.
# Other collectors must opt in after their source and lifecycle are audited.
_SHARED_SCAN_MODULES = frozenset(("elapsed_duration_audit", "duplicate_groups"))
_MAX_SCAN_CONSUMERS = 4
_MAX_DURATION_SUBSCRIBERS = 16
_MAX_DURATION_PROJECTION = 32


def _duration_family(jobs):
    if len(jobs) < 2:
        return False
    key = getattr(jobs[0].module, "duration_family_key", None)
    if key is None or len({f for item in jobs for f in item.body["_source"]}) > _MAX_DURATION_PROJECTION:
        return False
    first = key(jobs[0].definition, jobs[0].context)
    return first is not None and all(key(item.definition, item.context) == first for item in jobs[1:])


def _scan_groups(requests, *, allow_duration_family=False):
    candidates = {}
    for req in requests:
        if (not req.scroll or not req.body or req.definition.inputs
                or req.definition.module not in _SHARED_SCAN_MODULES
                or not callable(getattr(req.module, "record_collector", None))):
            continue
        fields = req.body.get("_source")
        if (not isinstance(fields, list) or not fields
                or any(not isinstance(name, str) or not name or any(c in name for c in ".*?") for name in fields)):
            continue
        data = req.context.get("data_profile") or {}
        if data.get("connected_read_only") and not set(fields) <= (data.get("field_types") or {}).keys():
            continue
        body = {k: v for k, v in req.body.items() if k != "_source"}
        scope = req.record_scope
        try:
            # Equal serialization is deliberately conservative; ordered raw
            # Elasticsearch DSL and each reader's specified sort stay intact.
            key = (json.dumps(body, ensure_ascii=False, separators=(",", ":")),
                   None if scope is None else (scope.where, scope.timezone),
                   id(req.context.get("data_profile")), id(req.context.get("snapshot")), id(req.context.get("es")),
                   req.definition.params.get("scope") or "default", _intake_reader(req))
            candidates.setdefault(key, []).append(req)
        except (TypeError, ValueError):
            continue
    groups = {}
    for items in candidates.values():
        families = {}
        if allow_duration_family:
            for req in items:
                key = getattr(req.module, "duration_family_key", None)
                if key and (signature := key(req.definition, req.context)) is not None:
                    families.setdefault(signature, []).append(req)
        admitted = set()
        for requests in families.values():
            if len(requests) < len(items) and len(requests) <= _MAX_SCAN_CONSUMERS:
                # A small cohort already shares the original scan with
                # other compatible collectors. Do not create an extra read.
                continue
            for i in range(0, len(requests), _MAX_DURATION_SUBSCRIBERS):
                group = tuple(requests[i:i + _MAX_DURATION_SUBSCRIBERS])
                if _duration_family(group):
                    groups[group[0].definition.id] = group
                    admitted.update(item.definition.id for item in group)
        rest = [item for item in items if item.definition.id not in admitted]
        for i in range(0, len(rest), _MAX_SCAN_CONSUMERS):
            group = tuple(rest[i:i + _MAX_SCAN_CONSUMERS])
            if len(group) > 1:
                groups[group[0].definition.id] = group
    return groups


def _planned_rounds(requests, groups):
    followers = {item.definition.id: leader for leader, group in groups.items() for item in group[1:]}
    rounds = {req.definition.id: i for i, req in enumerate(
        (req for req in requests if req.scroll and req.definition.id not in followers), start=1)}
    return rounds, followers


def _consume_shared_scan(page, consumers, phases=None, labels=()):
    projections = {}
    prepared = {}
    for i, (collector, fields, key) in enumerate(consumers):
        if fields not in projections:
            started = monotonic()
            projections[fields] = [
                {**hit, "_source": {k: v for k, v in (hit.get("_source") or {}).items() if k in fields}}
                for hit in page
            ]
            if phases is not None:
                phases["projection"] += monotonic() - started
        hits = projections[fields]
        hook = getattr(collector, "shared_page", None)
        if hook is not None and key is not None and key not in prepared:
            started = monotonic()
            prepared[key] = hook.prepare(hits)
            if phases is not None:
                phases["shared_prepare"] += monotonic() - started
        started = monotonic()
        if hook is None or key is None:
            collector.consume(hits)
        else:
            hook.consume(hits, prepared[key])
        if phases is not None:
            phases["consume:" + labels[i]] += monotonic() - started


def _normalize_scanned(es, index, req, inputs, on_progress, position, metric_total, *, partners=(),
                       snapshot=None, collector_stack=None, legacy_intake_scroll=False,
                       allow_duration_family=True, scan_round=""):
    """Read once, preserve each original projection, publish at the requested positions."""
    jobs = (req, *partners)
    mid = " + ".join(job.definition.id for job in jobs)
    fields = list(dict.fromkeys(field for job in jobs for field in job.body["_source"])) if partners else None
    scan_body = {**req.body, "_source": fields} if partners else req.body
    page_budget = None
    intake_scan_rows = None
    if _intake_reader(req):
        settings = _intake_settings(req.context)
        intake_scan_rows = settings.es_intake_scan_rows
        if legacy_intake_scroll:
            scan_body = {**scan_body, "size": min(scan_body["size"], 256)}
        else:
            page_budget = PageBudget(min(scan_body["size"], settings.es_intake_page_rows),
                                     settings.es_intake_page_bytes, settings.es_intake_row_bytes)
    started = monotonic()
    last_update = started
    wait = 0.0
    pages_seen = scanned = processed = nonempty_pages = 0
    exact = None
    from .standalone.duration_distribution import EDGES
    from .standalone.similar_review import SPILL, deployment_limits, enabled as similar_enabled

    def has_distribution(job):
        return job.definition.module == "elapsed_duration_audit" and EDGES in job.definition.params

    spill = [job for job in jobs if job.definition.module == "duplicate_groups"
             and job.definition.params.get(SPILL) is True and similar_enabled(job.definition.params)]
    limits = [(job.definition.id, job.context.get("_review_spill_limits") or deployment_limits(job.definition.params))
              for job in spill]
    from .standalone.topic_text_review import MEMBERS, MemberBudget

    limits.extend((job.definition.id, MemberBudget.deployment()) for job in jobs
                  if job.definition.module == "topic_facts" and job.definition.params.get(MEMBERS) is True)
    local_exact = req.record_scope is not None and (bool(limits) or any(has_distribution(job) for job in jobs))
    requires_exact = local_exact or req.record_scope is None and any(
        getattr(job.module, "requires_exact_scan", lambda _: False)(job.definition)
        for job in jobs
    )
    complete = exhausted = False
    from collections import defaultdict

    phases = defaultdict(float)
    reducing = None
    family = allow_duration_family and (snapshot is not None or req.record_scope is not None) and _duration_family(jobs)
    labels = [job.definition.id for job in jobs]

    def measure_next(pages):
        before = monotonic()
        try:
            return next(pages, None)
        finally:
            phases["page_fetch_elapsed"] += monotonic() - before

    def report(state, *, force=False, active=None):
        nonlocal last_update
        if on_progress is None:
            return
        now = monotonic()
        if not force and now - last_update < 1:
            return
        last_update = now
        count = f"{scanned:,}/{exact:,}" if exact else f"{scanned:,}"
        current, at = (mid, position) if active is None else active
        prefix = scan_round if active is None else ""
        emit(on_progress, "metrics", at, metric_total,
             f"{prefix}{current}：{state} · 已扫描 {count} 条明细 · 本地已处理 {processed:,} 条")

    def read_hits(pages, pool=None):
        nonlocal wait, exact, pages_seen, scanned, processed, exhausted, nonempty_pages
        pending_page = None
        while True:
            before = monotonic()
            try:
                page = measure_next(pages) if pending_page is None else pending_page.result()
                pending_page = None
            finally:
                wait += monotonic() - before
            if page is None:
                exhausted = True
                report("正在归并结果" if scanned else "没有匹配明细，正在生成空结果", force=True)
                return

            hits = page["hits"]
            if pages_seen == 0:
                exact = exact_hit_count(hits)
                if requires_exact and exact is None:
                    raise IncompleteSearch("数据源未确认准确明细总数，不能生成全量指标结果")
                if exact is not None:
                    if intake_scan_rows is not None and exact > intake_scan_rows:
                        raise ValueError(f"入库核对需要完整读取 {exact:,} 行，超过本部署扫描预算 "
                                         f"{intake_scan_rows:,} 行；未返回部分结果")
                    for metric_id, limit in limits:
                        try:
                            limit.check_scan(exact, trusted=True)
                        except ValueError as exc:
                            raise ValueError(f"指标「{metric_id}」：{exc}") from exc
            rows = hits["hits"]
            pages_seen += 1
            scanned += len(rows)
            if rows:
                nonempty_pages += 1
                report("正在处理当前页", force=pages_seen == 1)
                if pool is not None and exact is not None and scanned < exact:
                    pending_page = pool.submit(measure_next, pages)
                yield rows
                processed += len(rows)
                if exact is None or scanned < exact:
                    report("正在读取下一页", force=pages_seen == 1)

    try:
        if req.record_scope is not None:
            source = (runtime.record_pages(req.record_scope, req.context, scan_body["_source"], exact_total=True)
                      if local_exact else runtime.record_pages(req.record_scope, req.context, scan_body["_source"]))
        elif page_budget is not None:
            if snapshot is None:
                raise RuntimeError("自适应入库扫描需要单一 ES 快照")
            source = snapshot.pages(scan_body, budget=page_budget, checkpoint=lambda: report("正在缩小分页"))
        elif snapshot is not None:
            source = snapshot.pages(scan_body)
        else:
            source = scroll_pages(es, index, scan_body)
        with closing(source) as pages:
            def checkpoint():
                report("正在归并结果" if reducing is None else f"正在归并 {reducing[0]}",
                       active=reducing)

            def measure_single(kind, callback, *args):
                nonlocal reducing
                if kind == "finish":
                    reducing = (req.definition.id, position)
                before = monotonic()
                try:
                    if reducing is not None:
                        report(f"正在归并 {reducing[0]}", force=True, active=reducing)
                    return callback(*args)
                finally:
                    reducing = None
                    phases[f"{kind}:{req.definition.id}"] += monotonic() - before

            context = {**req.context, "metric_inputs": inputs, "_scan_checkpoint": checkpoint,
                       "_scan_measure": measure_single, "_intake_scan_rows": intake_scan_rows}
            if family:
                consume_family, finish_family = req.module.record_family([job.definition for job in jobs], context, fields)
                selected = frozenset(fields)
                with (ThreadPoolExecutor(max_workers=1) if req.record_scope is None else nullcontext()) as pool:
                    for page in read_hits(pages, pool):
                        before = monotonic()
                        # Give the fused consumer only the union already
                        # authorized for this family, never metadata or other fields.
                        rows = [{"_source": {k: v for k, v in (hit.get("_source") or {}).items() if k in selected}}
                                for hit in page]
                        phases["projection"] += monotonic() - before
                        before = monotonic()
                        consume_family(rows)
                        phases["consume:duration_family"] += monotonic() - before
            elif not partners:
                result = req.module.normalize_pages(req.definition, read_hits(pages), context)
            else:
                exact_stores = {}
                if requires_exact and collector_stack is not None and (snapshot is not None or req.record_scope is not None):
                    from .standalone.duplicate_groups import shared_exact_stores

                    exact_stores = shared_exact_stores(jobs, collector_stack)

                def register(job, context):
                    if (lease := exact_stores.get(job.definition.id)) is not None:
                        context = {**context, "_scan_exact_store": lease}
                    collector = job.module.record_collector(job.definition, context)
                    if getattr(collector, "close", None) is not None:
                        # A later finish or another metric can fail. Register
                        # each resource immediately on the report's stack.
                        if collector_stack is None:
                            with collector:
                                raise RuntimeError("需要受管的指标临时存储生命周期")
                        collector_stack.enter_context(collector)
                    return collector

                collectors = [register(job, context if job is req else {
                    **job.context, "metric_inputs": {}, "_scan_checkpoint": checkpoint,
                    "_intake_scan_rows": intake_scan_rows,
                }) for job in jobs]
                keys = [collector.shared_page.key if getattr(collector, "shared_page", None) else None
                        for collector in collectors]
                consumers = [(collector, frozenset(job.body["_source"]),
                              key if key is not None and keys.count(key) > 1 else None)
                             for job, collector, key in zip(jobs, collectors, keys, strict=True)]
                # Native intake admits at most one bounded page at a time.
                with (ThreadPoolExecutor(max_workers=1) if req.record_scope is None and page_budget is None
                      else nullcontext()) as pool:
                    for page in read_hits(pages, pool):
                        _consume_shared_scan(page, consumers, phases, labels)
        if not exhausted or (requires_exact and (exact is None or scanned != exact)):
            raise IncompleteSearch("指标未读取全部分页，未使用不完整结果")
        complete = True

        def mark(job, output):
            if (requires_exact and getattr(job.module, "requires_exact_scan", lambda _: False)(job.definition)
                    and (req.record_scope is None or has_distribution(job))):
                from .standalone.result_key_join import mark_native_exact

                return mark_native_exact(job.definition, output, exact)
            return output

        def finish(job, callback, at=position):
            nonlocal reducing
            reducing = (job.definition.id, at)
            before = monotonic()
            try:
                if job is req:
                    report(f"正在归并 {job.definition.id}", force=True, active=reducing)
                return mark(job, callback())
            finally:
                reducing = None
                logger.info("Metric finish %s elapsed=%.3fs", job.definition.id, monotonic() - before)

        if family:
            return finish(req, lambda: finish_family(req.definition.id)), {
                job.definition.id: (lambda at=position, job=job: finish(job, lambda: finish_family(job.definition.id), at))
                for job in partners
            }
        if partners:
            return finish(req, collectors[0].finish), {
                job.definition.id: (lambda at=position, job=job, collector=collector: finish(job, collector.finish, at))
                for job, collector in zip(partners, collectors[1:], strict=True)
            }
        return mark(req, result)
    finally:
        if page_budget is not None:
            wait = page_budget.wait
        logger.info(
            "Metric scan %s %s pages=%d scanned=%d processed=%d matched=%s page_wait=%.3fs processing=%.3fs consumers=%d nonempty_pages=%d",
            mid, "finished" if complete else "incomplete", pages_seen, scanned, processed,
            exact if exact is not None else "unknown", wait, max(0, monotonic() - started - wait), len(jobs), nonempty_pages,
        )
        logger.info("Record scan phases %s %s", mid,
                    json.dumps({k: round(v, 4) for k, v in phases.items()}, separators=(",", ":")))
        if page_budget is not None:
            logger.info("Intake pages %s peak_admitted_bytes=%d resize_retries=%d max_rows=%d",
                        mid, page_budget.peak_bytes, page_budget.retries, page_budget.max_rows)


def _parallel_searches(es, index, requests, stack):
    def independent(req):
        return (req.standalone and not req.scroll and not req.definition.inputs
                and not getattr(req.module, "REQUIRES_LLM", False))

    eligible = iter(filter(independent, requests))
    pool = None
    pending = {}

    def search(req):
        start = monotonic()
        response = es.search(index=index, body=req.body)
        logger.info("Independent search %s elapsed=%.3fs", req.definition.id, monotonic() - start)
        return response

    for req in requests:
        mid = req.definition.id
        if independent(req):
            if not pending:
                group = {}
                for _ in range(4):
                    item = next(eligible, None)
                    if item is None:
                        break
                    try:
                        key = json.dumps(item.body, ensure_ascii=False, separators=(",", ":"))
                    except (TypeError, ValueError):
                        key = object()
                    group.setdefault(key, []).append(item)
                if pool is None:
                    pool = stack.enter_context(ThreadPoolExecutor(max_workers=4))
                logger.info("Independent searches: %d queries for %d metrics", len(group), sum(map(len, group.values())))
                for items in group.values():
                    future = pool.submit(search, items[0])
                    for item in items:
                        pending[item.definition.id] = (future, len(items) > 1)
            yield req, pending.pop(mid)
        else:
            yield req, None


def execute_metrics(
    es: Elasticsearch | None,
    metric_ids: tuple[str, ...],
    metrics_config: list[dict],
    context: dict[str, Any],
    *,
    skip_llm: bool = False,
    on_progress: ProgressCallback | None = None,
    model_name: str | None = None,
) -> dict[str, dict[str, Any]]:
    with ExitStack() as stack:
        return _execute(es, metric_ids, metrics_config, context, stack, skip_llm, on_progress, model_name)


def _reuse_blocker(value: Any) -> str | None:
    if not isinstance(value, dict):
        return "incomplete"
    coverage = value.get("rowset_coverage", {})
    states = tuple(coverage.values()) if isinstance(coverage, dict) else ()
    status = value.get("status")
    if status in ("unavailable", "denied", "missing_source") or any(
        state in ("unavailable", "denied") for state in states
    ):
        return "unavailable"
    similarity = value.get("similar_review")
    if isinstance(similarity, dict):
        if similarity.get("status") not in ("ok", "empty"):
            return "incomplete"
        if "spool_disk_limit_bytes" in similarity:
            from .standalone.similar_spool import Limits

            try:
                requested = similarity.get("work_requested")
                if type(requested) is not int or similarity.get("work_limit") != min(
                    requested, Limits.deployment().work_units
                ):
                    return "coverage_unknown"
            except ValueError:
                return "coverage_unknown"
    if value.get("topic_review_exact_members") is True:
        from .standalone.topic_text_review import MemberBudget

        try:
            if not MemberBudget.deployment().matches(value):
                return "coverage_unknown"
        except ValueError:
            return "coverage_unknown"
    if ("_error" in value or value.get("mock") or value.get("sample")
            or value.get("complete") is False or value.get("approximate") is True
            or any(value.get(key) for key in ("truncated", "truncatedRowSets", "rows_omitted", "errors"))
            or status in ("failed", "error", "incomplete", "cancelled", "partial", "incompatible", "undefined")
            or any(state in ("limited", "partial") for state in states)):
        return "incomplete"
    # Old duration output carried no receipt for this partition. Do not let
    # an existing cache prevent the exact reader from verifying it now.
    from .standalone import duration_distribution

    if (any(key in value for key in (duration_distribution.ROWS, duration_distribution.SUMMARY))
            and (not isinstance(coverage, dict) or coverage.get(duration_distribution.ROWS) != "complete")):
        return "coverage_unknown"
    # Omission, as on legacy exact/native outputs, is not an explicit claim
    # of unknown coverage. A published rowset state must be verified complete.
    if (status == "unknown" or ("complete" in value and value["complete"] is not True)
            or not isinstance(coverage, dict) or any(state != "complete" for state in states)):
        return "coverage_unknown"
    return None


def reusable_result(value: Any) -> bool:
    return _reuse_blocker(value) is None


def _mixed_es(requests, context):
    return (not local(context.get("data_profile") or {})
            and any(req.analysis is not None for req in requests)
            and any(req.scroll for req in requests))


def _audited_text_reader(req):
    if not req.scroll or req.definition.module != "duplicate_groups":
        return False
    from .standalone import duplicate_exact, same_record_signals, similar_review

    params = req.definition.params
    # Joint review publishes only its deterministic public count tables. The
    # adjacent summary has no position/record evidence and uses sorted partitions.
    return (params.get(duplicate_exact.DIAGNOSTICS) is True
            or params.get(same_record_signals.DUPLICATE_MODE) is True
            or (params.get(similar_review.ONLY) is True and params.get(similar_review.SPILL) is True
                and params.get(similar_review.SUMMARY) is True and params.get(similar_review.MODE) is not True
                and params.get(similar_review.METHOD) == similar_review.ADJACENT))


def _mixed_similarity_limits(requests):
    from .standalone.similar_review import SPILL, deployment_limits, enabled

    return {req.definition.id: deployment_limits(req.definition.params) for req in requests
            if req.scroll and req.definition.module == "duplicate_groups"
            and req.definition.params.get(SPILL) is True and enabled(req.definition.params)}


def _mixed_receipt_plan(requests, context):
    # Audit each source shape before opting it in. Other native modules can
    # read metadata, auxiliary sources, or opaque DSL outside this proof.
    if context.get("archive_order_capture") or context.get("auxiliary_evidence") or context.get("_shared_elastic_source"):
        return None
    approved = all(
        (req.definition.module == "aggregate" and req.analysis is not None)
        or (req.definition.module == "elapsed_duration_audit" and req.scroll)
        or _intake_reader(req) or _audited_text_reader(req)
        or (req.definition.module in ("row_formula", "result_key_join", "result_projection")
            and req.body is None and req.analysis is None and bool(req.definition.inputs))
        for req in requests
    )
    if not approved or any(metric_uses_llm({**req.definition.params, "module": req.definition.module})
                           for req in requests):
        return None
    from dataclasses import asdict
    from terminator.data.revisions import digest

    plan = [(req.definition.id, req.definition.inputs, req.body,
             asdict(req.analysis) if req.analysis is not None else None) for req in requests]
    # Deployment capacity belongs to this sealed plan, not to the profile.
    budget = {}
    if any(_intake_reader(req) for req in requests):
        budget["intakeScanRows"] = _intake_settings(context).es_intake_scan_rows
    similarity = _mixed_similarity_limits(requests)
    if similarity:
        budget["similarity"] = {mid: asdict(limit) for mid, limit in similarity.items()}
    return digest({"metrics": plan, **budget} if budget else plan), similarity


def _prepared_requests(es, metric_ids, metrics_config, context, skip_llm):
    definitions = required_definitions(metric_ids, metrics_config)
    by_id = {m["id"]: m for m in metrics_config}
    validate_links((by_id[mid] for mid in definitions), by_id)
    if local(context.get("data_profile") or {}):
        for mid in definitions:
            runtime.validate_local_fact_bindings(by_id[mid], by_id)
    metric_context = runtime.pin({**context, "es": es, "skip_llm": skip_llm})
    from terminator.data import auxiliary_evidence

    if "auxiliary_evidence" not in metric_context and metric_context.get("profile_path"):
        from pathlib import Path

        metric_context["auxiliary_evidence"] = auxiliary_evidence.freeze(
            Path(metric_context["profile_path"]), metric_context.get("data_profile") or {},
            (by_id[mid] for mid in definitions), origin=metric_context.get("auxiliary_evidence_origin"))
    metric_context["evidence_definitions"] = by_id
    cached = metric_context.pop("_verified_preview", None) or {}
    evidence = metric_context.pop("_summary_input_es_evidence", None)
    requests = [_request(definition, metric_context) for definition in definitions.values()]
    mixed = _mixed_es(requests, metric_context)
    snapshot_note = "方案当前包含不能用同一份完整快照核实的统计"
    receipt = metric_context.pop("_mixed_es_receipt", None)
    if mixed:
        whole = None
        # Never combine ordinary cached observations with this PIT, even if
        # each separate result happens to have a matching legacy key.
        cached = {}
        if receipt is not None and (plan := _mixed_receipt_plan(requests, metric_context)):
            seal, similarity = plan
            if similarity:
                scan_requests = tuple(requests)
                for req in scan_requests:
                    if req.definition.id in similarity:
                        req.context["_review_spill_limits"] = similarity[req.definition.id]

                def same_similarity_capacity():
                    try:
                        return _mixed_similarity_limits(scan_requests) == similarity
                    except ValueError:
                        return False

                receipt.require_runtime(same_similarity_capacity)
            metric_context["_active_mixed_receipt"] = receipt
            whole = receipt.load(seal)
            snapshot_note = receipt.note
        elif receipt is None:
            snapshot_note = "当前没有可核实的同源完整快照回执"
        if (receipt is not None and isinstance(whole, dict) and set(whole) == set(definitions)
                and all(reusable_result(value) for value in whole.values())):
            receipt.reused = True
            cached = whole
    portable = {req.definition.id for req in requests if req.analysis is not None}
    for req in requests:
        if portable.intersection(req.definition.inputs.values()) and req.body is not None:
            raise ValueError(f"指标 {req.definition.id} 绑定通用分析后不能附带新的 ES 查询")
    reused = {}
    independent = set()
    work = []
    for position, req in enumerate(requests):
        definition = req.definition
        mid = definition.id
        needs_model = metric_uses_llm({**definition.params, "module": definition.module})
        model = not skip_llm and needs_model
        reason = "snapshot_recompute" if mixed else "not_verified"
        if definition.module == "sample_records":
            reason = "raw_sample"
        elif needs_model and not hasattr(req.module, "complete_preview"):
            reason = "model"
        elif mid in cached and (blocker := _reuse_blocker(cached[mid])):
            reason = blocker
        elif not independent.issuperset(definition.inputs.values()):
            reason = "dependency"
        elif mid in cached:
            reason = "snapshot_verified" if mixed else "verified"
            reused[mid] = cached[mid]
            if not needs_model:
                independent.add(mid)
            requests[position] = replace(req, body=None, analysis=None, standalone=False, scroll=False)
        work.append({
            "metric": mid,
            "work": ("reuse" if mid in reused else "scan" if req.scroll else
                     "query" if req.body is not None or req.analysis is not None or req.local_scope is not None else "derive"),
            "model": model, "reason": reason,
            **({"snapshotNote": snapshot_note} if reason == "snapshot_recompute" else {}),
        })
    return requests, portable, metric_context, evidence, reused, independent, work


def inspect_metric_work(es, metric_ids, metrics_config, context):
    """Preview actual work selection; a bounded ES count never fetches detail rows."""
    requests, _, prepared, _, _, _, work = _prepared_requests(es, metric_ids, metrics_config, context, False)
    mixed = _mixed_es(requests, prepared)
    groups = _scan_groups(requests, allow_duration_family=mixed or local(prepared.get("data_profile") or {}))
    rounds, followers = _planned_rounds(requests, groups)
    for item in work:
        if item["work"] == "scan":
            mid = item["metric"]
            item["scanRound"] = rounds[followers.get(mid, mid)]
            item["scanRounds"] = len(rounds)
    if mixed and es is not None:
        estimated = {}
        for req, item in zip(requests, work, strict=True):
            if item["work"] != "scan":
                continue
            query = req.body.get("query") or {"match_all": {}}
            signature = json.dumps(query, ensure_ascii=False, sort_keys=True)
            if signature not in estimated and len(estimated) < 4:
                try:
                    reply = es.options(request_timeout=2, max_retries=0).count(index=prepared["es_index"], query=query)
                    shards = reply.get("_shards") or {}
                    total = reply.get("count")
                    exact = (not reply.get("terminated_early") and not shards.get("failed")
                             and shards.get("total") and shards.get("successful") == shards.get("total"))
                    estimated[signature] = total if exact and type(total) is int and total >= 0 else None
                except Exception:
                    estimated[signature] = None
            if (estimate := estimated.get(signature)) is not None:
                item["estimatedRows"] = estimate
    return work


def _execute(es, metric_ids, metrics_config, context, stack, skip_llm, on_progress, model_name):
    requests, portable, metric_context, evidence, reused, independent, work = _prepared_requests(
        es, metric_ids, metrics_config, context, skip_llm)
    context["_verified_preview_used"] = bool(reused)
    active_receipt = metric_context.get("_active_mixed_receipt")
    if not skip_llm:
        logger.info("Report metric work: %s", json.dumps(work, ensure_ascii=False, separators=(",", ":")))
    if reused:
        logger.info("Reused preview computation for %d of %d metrics", len(reused), len(requests))
        emit(on_progress, "profile", 1, 1, f"复用已核对的统计 {len(reused)} 个，按需补充模型分析")
    batch = [req for req in requests if req.body is not None and not req.standalone]
    index = context.get("es_index", "")
    responses: dict[str, Any] = {}
    mixed_es = _mixed_es(requests, metric_context)
    groups = _scan_groups(requests, allow_duration_family=mixed_es or local(metric_context.get("data_profile") or {}))
    scan_rounds, _ = _planned_rounds(requests, groups)
    logger.info("Record scan plan rounds=%d requested_metrics=%d", len(scan_rounds), sum(req.scroll for req in requests))
    if groups:
        logger.info("Shared record scan groups=%d consumers=%d", len(groups), sum(map(len, groups.values())))
    deferred = {}
    snapshot = None
    if mixed_es:
        snapshot = stack.enter_context(PointInTime(es, index))
        scoped = SimpleNamespace(search=snapshot.read, count=snapshot.count,
                                 indices=SimpleNamespace(get_field_mapping=snapshot.field_mapping))
        for req in requests:
            req.context["es"] = scoped
        logger.info("Metric plan: mixed ES scans and aggregations share one data snapshot")
    intake_snapshot = snapshot
    legacy_intake_scroll = False
    if intake_snapshot is None and any(_intake_reader(req) for req in requests):
        # Except for an established local index selector, only this reader
        # needs a PIT on an otherwise native plan. Connected read-only and
        # mixed plans keep the existing strict concrete-index boundary.
        data = metric_context.get("data_profile") or {}
        legacy_intake_scroll = not data.get("connected_read_only") and _legacy_intake_selector(index)
        if legacy_intake_scroll:
            logger.info("ES native intake uses legacy selector pagination (ceiling 256)")
        else:
            intake_snapshot = stack.enter_context(PointInTime(es, index))
    if portable.difference(reused):
        execute = (runtime.open_executor(stack, metric_context, index, snapshot=snapshot)
                   if snapshot else runtime.open_executor(stack, metric_context, index))
        for req in requests:
            if req.analysis:
                req.context["execute_analysis"] = execute
    logger.info("Metric plan: %d unique metrics (%d batched, %d standalone, %d derived, %d portable)",
                len(requests), len(batch), sum(req.standalone for req in requests),
                sum(req.body is None and req.analysis is None for req in requests),
                sum(req.analysis is not None for req in requests))
    total_metrics = len(requests)
    emit(
        on_progress,
        "plan",
        0,
        total_metrics,
        f"指标计划 {total_metrics} 个（批量 {len(batch)}、独立 "
        f"{sum(req.standalone for req in requests)}、通用 {sum(req.analysis is not None for req in requests)}、"
        f"派生 {sum(req.body is None and req.analysis is None for req in requests)}）",
    )
    if batch:
        emit(on_progress, "query", 0, 1, f"一次批量查询 {len(batch)} 个指标")
        searches = [part for req in batch for part in ({}, req.body)]
        batch_start = monotonic()
        replies = ([snapshot.search(req.body, phase=f"批量指标 {req.definition.id}") for req in batch]
                   if snapshot else es.msearch(index=index, searches=searches)["responses"])
        logger.info("Batch search elapsed=%.3fs", monotonic() - batch_start)
        if len(replies) != len(batch):
            raise RuntimeError("Elasticsearch did not return all metric responses")
        for req, reply in zip(batch, replies, strict=True):
            responses[req.definition.id] = reply
        emit(on_progress, "query", 1, 1, f"批量查询返回 {len(replies)} 份结果")

    llm_flags = [
        on_progress is not None and not skip_llm and metric_uses_llm({**req.definition.params, 'module': req.definition.module})
        for req in requests
    ]
    llm_total = sum(llm_flags)
    llm_seen = 0
    results = {}
    skipped: set[str] = set()
    # Do not let concurrent native queries race to replace the snapshot ID.
    scheduled = ((req, None) for req in requests) if snapshot else _parallel_searches(es, index, requests, stack)
    for position, (req, pending) in enumerate(scheduled):
        started = monotonic()
        mid = req.definition.id
        if skip_llm and getattr(req.module, "REQUIRES_LLM", False):
            results[mid] = {"_error": f"「{mid}」需要调用大模型，不在预览范围内"}
            skipped.add(mid)
            emit(on_progress, "metrics", position + 1, total_metrics,
                 f"第 {position + 1}/{total_metrics} 个指标：{mid}（跳过，不调模型）")
            continue
        missing = [dep for dep in (req.definition.inputs or {}).values() if dep in skipped]
        if missing:
            results[mid] = {
                "_error": f"「{mid}」依赖 {missing[0]}，而它需要调用大模型"
            }
            skipped.add(mid)
            emit(on_progress, "metrics", position + 1, total_metrics,
                 f"第 {position + 1}/{total_metrics} 个指标：{mid}（跳过，依赖 {missing[0]}）")
            continue
        if llm_flags[position]:
            llm_seen += 1
            model = f"（{model_name}）" if model_name else ""
            emit(on_progress, "metrics", position, total_metrics,
                 f"模型指标 {llm_seen}/{llm_total}：{mid}{model}")
        else:
            emit(on_progress, "metrics", position, total_metrics, f"正在分析 {mid}")
        try:
            inputs = {name: results[dep] for name, dep in req.definition.inputs.items()}
            check_inputs(req.definition, inputs)
            if mid in reused:
                result = reused[mid]
                if mid not in independent:
                    result = req.module.complete_preview(req.definition, result, req.context)
                results[mid] = result
                continue
            streaming = req.scroll and hasattr(req.module, "normalize_pages")
            if streaming:
                intake = _intake_reader(req)
                record_snapshot = intake_snapshot if intake else snapshot
                scroll_selector = intake and legacy_intake_scroll
                scan_round = (f"第 {scan_rounds[mid]}/{len(scan_rounds)} 计划扫描轮 · "
                              if mid in scan_rounds else "")
                if evidence and req.record_scope is None:
                    evidence(mid, req.body, {})
                if mid in deferred:
                    emit(on_progress, "metrics", position, total_metrics, f"正在归并 {mid}（已完成明细扫描）")
                    results[mid] = deferred.pop(mid)(position)
                elif mid in groups:
                    group = groups[mid]
                    from .standalone.duration_quality_cube import SharedQualityLimit

                    try:
                        results[mid], pending_finishes = _normalize_scanned(
                            es, index, req, inputs, on_progress, position, total_metrics,
                            partners=group[1:], snapshot=record_snapshot, collector_stack=stack,
                            legacy_intake_scroll=scroll_selector, scan_round=scan_round,
                        )
                    except SharedQualityLimit:
                        # Only fused scans can raise this and those require
                        # the same PIT or a pinned local dataset. Existing
                        # per-consumer cardinality still governs the fallback.
                        logger.info("Duration family reached group budget; retry within the original snapshot: %s", mid)
                        pending_finishes = {}
                        size = _MAX_SCAN_CONSUMERS
                        batches = (len(group) + size - 1) // size
                        for batch, start in enumerate(range(0, len(group), size), start=1):
                            first, *other = group[start:start + size]
                            retry_round = f"同快照补扫 {batch}/{batches}（共享分组超过预算） · "
                            answer = _normalize_scanned(
                                es, index, first, {}, on_progress, position, total_metrics,
                                partners=other, snapshot=record_snapshot, collector_stack=stack,
                                allow_duration_family=False, scan_round=retry_round,
                            )
                            output, tail = answer if other else (answer, {})
                            pending_finishes.update(tail)
                            if first is req:
                                results[mid] = output
                            else:
                                pending_finishes[first.definition.id] = lambda _at, value=output: value
                    deferred.update(pending_finishes)
                else:
                    results[mid] = _normalize_scanned(
                        es, index, req, inputs, on_progress, position, total_metrics, snapshot=record_snapshot,
                        legacy_intake_scroll=scroll_selector, scan_round=scan_round,
                    )
                continue
            if req.analysis is not None:
                response = runtime.run(req.analysis, mid, req.context)
                if req.local_legacy:
                    response = runtime.LOCAL_ADAPTERS[req.definition.module].response(req.definition, response, req.context)
            elif req.local_scope is not None:
                from terminator.analysis.portable.duckdb import legacy_scope_read

                snapshot = req.context["snapshot"]
                response = legacy_scope_read(req.local_scope, snapshot)
                logger.info("analysis metric=%s engine=duckdb version=%s scoped=%s",
                            mid, snapshot.version, req.definition.module)
            elif req.body is None:
                response = {}
            elif req.scroll:
                response = _scroll(es, index, req.body, snapshot)
            elif pending:
                future, shared = pending
                response = future.result()
                if shared:
                    response = deepcopy(getattr(response, "body", response))
            elif req.standalone:
                response = (snapshot.search(req.body, phase="独立指标查询") if snapshot
                            else es.search(index=index, body=req.body))
            else:
                response = responses[mid]
            if req.analysis is None and req.local_scope is None:
                check_search_result(response)
                if evidence and req.body is not None:
                    evidence(mid, req.body, response)
            metric_context = {**req.context, "metric_inputs": inputs}
            results[mid] = req.module.normalize(req.definition, response, metric_context)
            # Only direct ES results with known grouping fields can supply this exact-scope proof.
            if req.body is not None and req.definition.module in {"terms_distribution", "subcategory_regions", "trend_stats"}:
                from terminator.analysis.metrics.standalone.subcategory_regions import scope_proof

                results[mid]["_province_scope"] = scope_proof(req.definition, req.body, req.context, index)
        except PreviewCancelled:
            raise
        except Exception as exc:
            raise RuntimeError(f"Metric {mid} failed: {exc}") from exc
        finally:
            elapsed = monotonic() - started
            logger.info("Metric %s module=%s processing=%.3fs", mid, req.definition.module, elapsed)
            if mid in results:
                emit(on_progress, "metrics", position + 1, total_metrics,
                     f"第 {position + 1}/{total_metrics} 个指标：{mid} · {elapsed:.2f} 秒")
    if intake_snapshot is not None and intake_snapshot is not snapshot:
        intake_snapshot.check()
    if snapshot:
        snapshot.check()
        if active_receipt and set(results) == {req.definition.id for req in requests}:
            blockers = [f"{mid}:{reason}" for mid, value in results.items() if (reason := _reuse_blocker(value))]
            if not blockers:
                active_receipt.capture(results)
            else:
                logger.info("ES mixed receipt not sealed: %s", ", ".join(blockers))
    return results
