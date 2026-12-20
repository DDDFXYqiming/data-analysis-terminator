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
from terminator.data.es_snapshot import PointInTime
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
        scope = runtime.record_scope(module, definition, context)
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


def _scan_groups(requests):
    pending = {}
    groups = {}
    for req in requests:
        if not req.scroll or not hasattr(req.module, "record_collector") or req.definition.inputs:
            continue
        body = {k: v for k, v in req.body.items() if k != "_source"}
        try:
            serialized = json.dumps(body, ensure_ascii=False, separators=(",", ":"))
        except (TypeError, ValueError):
            continue
        key = serialized, req.record_scope.where if req.record_scope else None
        other = pending.get(key)
        if other is None or other.module is req.module:
            pending[key] = req
            continue
        fields = list(dict.fromkeys(other.body["_source"] + req.body["_source"]))
        if any(any(c in name for c in ".*?") for name in fields):
            continue
        groups[other.definition.id] = (replace(other, body={**other.body, "_source": fields}), req)
        del pending[key]
    return groups


def _normalize_scanned(es, index, req, inputs, on_progress, position, metric_total, partner=None, *, snapshot=None, collector_stack=None):
    """Show real document progress without treating it as completed metrics."""
    mid = req.definition.id
    if partner:
        mid += " + " + partner.definition.id
    started = monotonic()
    last_update = started
    wait = 0.0
    pages_seen = scanned = processed = 0
    exact = None
    requires_exact = req.record_scope is None and any(
        getattr(job.module, "requires_exact_scan", lambda _: False)(job.definition)
        for job in (req, partner) if job is not None
    )
    complete = exhausted = False

    def report(state, *, force=False):
        nonlocal last_update
        if on_progress is None:
            return
        now = monotonic()
        if not force and now - last_update < 1:
            return
        last_update = now
        count = f"{scanned:,}/{exact:,}" if exact else f"{scanned:,}"
        emit(on_progress, "metrics", position, metric_total,
             f"{mid}：{state} · 已扫描 {count} 条明细 · 本地已处理 {processed:,} 条")

    def read_hits(pages, pool=None):
        nonlocal wait, exact, pages_seen, scanned, processed, exhausted
        pending_page = None
        while True:
            before = monotonic()
            try:
                page = next(pages, None) if pending_page is None else pending_page.result()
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
                    raise IncompleteSearch("Elasticsearch 未确认准确明细总数，不能生成全量指标结果")
            rows = hits["hits"]
            pages_seen += 1
            scanned += len(rows)
            if rows:
                report("正在处理当前页", force=pages_seen == 1)
                if pool is not None and exact is not None and scanned < exact:
                    pending_page = pool.submit(next, pages, None)
                yield rows
                processed += len(rows)
                if exact is None or scanned < exact:
                    report("正在读取下一页", force=pages_seen == 1)

    try:
        if req.record_scope is not None:
            source = runtime.record_pages(req.record_scope, req.context, req.body["_source"])
        elif snapshot is not None:
            source = snapshot.pages(req.body)
        else:
            source = scroll_pages(es, index, req.body)
        with closing(source) as pages:
            context = {**req.context, "metric_inputs": inputs}
            if partner is None:
                result = req.module.normalize_pages(req.definition, read_hits(pages), context)
            else:
                def register(collector):
                    if getattr(collector, "close", None) is not None:
                        # Second.finish is deferred until its requested position.
                        # Keep both on the entire run's stack even if a later query fails.
                        if collector_stack is None:
                            with collector:
                                raise RuntimeError("需要受管的指标临时存储生命周期")
                        collector_stack.enter_context(collector)
                    return collector

                first = register(req.module.record_collector(req.definition, context))
                second = register(partner.module.record_collector(partner.definition,
                                  {**partner.context, "metric_inputs": {}}))
                with (ThreadPoolExecutor(max_workers=1) if req.record_scope is None else nullcontext()) as pool:
                    for page in read_hits(pages, pool):
                        first.consume(page)
                        second.consume(page)
                result = first.finish(), second.finish
        if not exhausted or (requires_exact and (exact is None or scanned != exact)):
            raise IncompleteSearch("指标未读取全部分页，未使用不完整结果")
        complete = True
        if requires_exact and exact is not None:
            from .standalone.result_key_join import mark_native_exact

            def mark(job, output):
                if getattr(job.module, "requires_exact_scan", lambda _: False)(job.definition):
                    return mark_native_exact(job.definition, output, exact)
                return output

            if partner is not None:
                first, finish_second = result
                return mark(req, first), lambda: mark(partner, finish_second())
            return mark(req, result)
        return result
    finally:
        logger.info(
            "Metric scan %s %s pages=%d scanned=%d processed=%d matched=%s page_wait=%.3fs processing=%.3fs",
            mid, "finished" if complete else "incomplete", pages_seen, scanned, processed,
            exact if exact is not None else "unknown", wait, max(0, monotonic() - started - wait),
        )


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
    if ("_error" in value or value.get("mock") or value.get("sample")
            or value.get("complete") is False or value.get("approximate") is True
            or any(value.get(key) for key in ("truncated", "truncatedRowSets", "rows_omitted", "errors"))
            or status in ("failed", "error", "incomplete", "cancelled", "partial", "incompatible", "undefined")
            or any(state in ("limited", "partial") for state in states)):
        return "incomplete"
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
    mixed_cache = _mixed_es(requests, metric_context) and bool(cached)
    if mixed_cache:
        # The old ES receipt does not attest that every result was read under
        # one PIT. Do not combine a cached observation with a new snapshot.
        cached = {}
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
        reason = "snapshot_recompute" if mixed_cache else "not_verified"
        if definition.module == "sample_records":
            reason = "raw_sample"
        elif needs_model and not hasattr(req.module, "complete_preview"):
            reason = "model"
        elif mid in cached and (blocker := _reuse_blocker(cached[mid])):
            reason = blocker
        elif not independent.issuperset(definition.inputs.values()):
            reason = "dependency"
        elif mid in cached:
            reason = "verified"
            reused[mid] = cached[mid]
            if not needs_model:
                independent.add(mid)
            requests[position] = replace(req, body=None, analysis=None, standalone=False, scroll=False)
        work.append({
            "metric": mid,
            "work": ("reuse" if mid in reused else "scan" if req.scroll else
                     "query" if req.body is not None or req.analysis is not None or req.local_scope is not None else "derive"),
            "model": model, "reason": reason,
        })
    return requests, portable, metric_context, evidence, reused, independent, work


def inspect_metric_work(es, metric_ids, metrics_config, context):
    """Use the same selection and built requests as execution, without running queries."""
    return _prepared_requests(es, metric_ids, metrics_config, context, False)[-1]


def _execute(es, metric_ids, metrics_config, context, stack, skip_llm, on_progress, model_name):
    requests, portable, metric_context, evidence, reused, independent, work = _prepared_requests(
        es, metric_ids, metrics_config, context, skip_llm)
    context["_verified_preview_used"] = bool(reused)
    if not skip_llm:
        logger.info("Report metric work: %s", json.dumps(work, ensure_ascii=False, separators=(",", ":")))
    if reused:
        logger.info("Reused preview computation for %d of %d metrics", len(reused), len(requests))
        emit(on_progress, "profile", 1, 1, f"复用已核对的统计 {len(reused)} 个，按需补充模型分析")
    batch = [req for req in requests if req.body is not None and not req.standalone]
    index = context.get("es_index", "")
    responses: dict[str, Any] = {}
    groups = _scan_groups(requests)
    deferred = {}
    snapshot = None
    if _mixed_es(requests, metric_context):
        snapshot = stack.enter_context(PointInTime(es, index))
        scoped = SimpleNamespace(search=snapshot.read, count=snapshot.count,
                                 indices=SimpleNamespace(get_field_mapping=snapshot.field_mapping))
        for req in requests:
            req.context["es"] = scoped
        logger.info("Metric plan: mixed ES scans and aggregations share one data snapshot")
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
                if evidence and req.record_scope is None:
                    evidence(mid, req.body, {})
                if mid in deferred:
                    results[mid] = deferred.pop(mid)()
                elif mid in groups:
                    merged, partner = groups[mid]
                    results[mid], deferred[partner.definition.id] = _normalize_scanned(
                        es, index, merged, inputs, on_progress, position, total_metrics, partner,
                        snapshot=snapshot, collector_stack=stack
                    )
                else:
                    results[mid] = _normalize_scanned(
                        es, index, req, inputs, on_progress, position, total_metrics, snapshot=snapshot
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
    if snapshot:
        snapshot.check()
    return results
