from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from elasticsearch import Elasticsearch

from terminator.analysis.metrics._llm_usage import metric_uses_llm
from terminator.analysis.metrics._protocol import MetricModule
from terminator.analysis.metrics._query_plan import (
    build_metric_definitions,
    is_standalone,
    order_metric_dependencies,
)
from terminator.analysis.metrics._registry import metric_module
from terminator.config.schema import MetricDefinition
from terminator.logger import get_logger
from terminator.progress import ProgressCallback, emit

logger = get_logger()


@dataclass(frozen=True)
class _Request:
    definition: MetricDefinition
    module: MetricModule
    context: dict[str, Any]
    body: dict[str, Any] | None
    standalone: bool
    scroll: bool


def _request(definition: MetricDefinition, context: dict[str, Any]) -> _Request:
    metric_context = dict(context)
    if definition.params.get("scope") == "all":
        metric_context["query"] = {"match_all": {}}
    module = metric_module(definition.module)
    query = module.build_query(definition, metric_context)
    if query is None:
        return _Request(definition, module, metric_context, None, False, False)
    body = dict(query)
    scroll = bool(body.pop("__scroll__", False))
    standalone = scroll or is_standalone(body)
    body.pop("__standalone__", None)
    body.setdefault("track_total_hits", True)
    return _Request(definition, module, metric_context, body, standalone, scroll)


def _check(response: Any) -> None:
    if error := response.get("error"):
        raise RuntimeError(str(error))
    if response.get("timed_out") or response.get("_shards", {}).get("failed"):
        raise RuntimeError("Elasticsearch returned incomplete search results")


def _scroll(es: Elasticsearch, index: str, body: dict[str, Any]) -> dict[str, Any]:
    page = es.search(index=index, body=body, scroll="2m")
    scroll_id = page.get("_scroll_id")
    try:
        _check(page)
        result = dict(page.body)
        hits = result["hits"]["hits"]
        while scroll_id and hits:
            page = es.scroll(scroll_id=scroll_id, scroll="2m")
            scroll_id = page.get("_scroll_id") or scroll_id
            _check(page)
            batch = page["hits"]["hits"]
            if not batch:
                break
            hits.extend(batch)
        return result
    finally:
        if scroll_id:
            try:
                es.clear_scroll(scroll_id=scroll_id)
            except Exception as exc:
                logger.warning("Could not clear metric scroll: %s", exc)


def _scroll_pages(es: Elasticsearch, index: str, body: dict[str, Any]):
    page = es.search(index=index, body=body, scroll="2m")
    scroll_id = page.get("_scroll_id")
    try:
        _check(page)
        yield page["hits"]["hits"]
        while scroll_id:
            page = es.scroll(scroll_id=scroll_id, scroll="2m")
            scroll_id = page.get("_scroll_id") or scroll_id
            _check(page)
            batch = page["hits"]["hits"]
            if not batch:
                break
            yield batch
    finally:
        if scroll_id:
            try:
                es.clear_scroll(scroll_id=scroll_id)
            except Exception as exc:
                logger.warning("Could not clear metric scroll: %s", exc)


def execute_metrics(
    es: Elasticsearch,
    metric_ids: tuple[str, ...],
    metrics_config: list[dict],
    context: dict[str, Any],
    *,
    skip_llm: bool = False,
    on_progress: ProgressCallback | None = None,
    model_name: str | None = None,
) -> dict[str, dict[str, Any]]:
    definitions = build_metric_definitions(metrics_config)
    if len(definitions) != len(metrics_config):
        raise ValueError("Duplicate metric IDs in metrics profile")
    order = order_metric_dependencies(metric_ids, definitions)
    # 可选模型增强（重复主题释义等）在预览中只算统计值，保留下游可用的数值。
    metric_context = {**context, "skip_llm": skip_llm}
    requests = [_request(definitions[mid], metric_context) for mid in order]
    batch = [req for req in requests if req.body is not None and not req.standalone]
    index = context["es_index"]
    responses: dict[str, Any] = {}
    logger.info("Metric plan: %d unique metrics (%d batched, %d standalone, %d derived)",
                len(requests), len(batch), sum(req.standalone for req in requests),
                sum(req.body is None for req in requests))
    total_metrics = len(requests)
    emit(
        on_progress,
        "plan",
        0,
        total_metrics,
        f"指标计划 {total_metrics} 个（批量 {len(batch)}、独立 "
        f"{sum(req.standalone for req in requests)}、派生 {sum(req.body is None for req in requests)}）",
    )
    if batch:
        emit(on_progress, "query", 0, 1, f"一次批量查询 {len(batch)} 个指标")
        searches = [part for req in batch for part in ({}, req.body)]
        replies = es.msearch(index=index, searches=searches)["responses"]
        if len(replies) != len(batch):
            raise RuntimeError("Elasticsearch did not return all metric responses")
        for req, reply in zip(batch, replies):
            responses[req.definition.id] = reply
        emit(on_progress, "query", 1, 1, f"批量查询返回 {len(replies)} 份结果")

    # 模型指标单独计数（规则见 `_llm_usage`：模块声明 + 可选模型增强都算）。
    # 一个 profile 常常一半时间耗在十来次模型回话上，「第 4/12 个模型指标」
    # 比「第 63/100 个指标」更能解释为什么慢。
    llm_flags = [
        on_progress is not None and not skip_llm and metric_uses_llm({**req.definition.params, 'module': req.definition.module})
        for req in requests
    ]
    llm_total = sum(llm_flags)
    llm_seen = 0
    results = {}
    # 被跳过的指标 id —— 依赖它们的下游也得跳过，否则会在 `inputs[...]` 上
    # 抛 KeyError，把整条 preview 拖进「真实分析失败，已降级为 mock」。
    skipped: set[str] = set()
    for position, req in enumerate(requests):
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
        # 模型指标是最慢的一段（单次几十秒起步）。**执行前**打点，把「在等谁」
        # 说出来 —— 等回来再报就晚了，用户已经盯着不动的进度条两分钟。
        if llm_flags[position]:
            llm_seen += 1
            model = f"（{model_name}）" if model_name else ""
            emit(on_progress, "metrics", position, total_metrics,
                 f"模型指标 {llm_seen}/{llm_total}：{mid}{model}")
        else:
            emit(on_progress, "metrics", position, total_metrics, f"正在分析 {mid}")
        try:
            streaming = req.scroll and hasattr(req.module, "normalize_pages")
            if streaming:
                inputs = {name: results[dep] for name, dep in req.definition.inputs.items()}
                results[mid] = req.module.normalize_pages(
                    req.definition, _scroll_pages(es, index, req.body), {**req.context, "metric_inputs": inputs}
                )
                continue
            if req.body is None:
                response = {}
            elif req.scroll:
                response = _scroll(es, index, req.body)
            elif req.standalone:
                response = es.search(index=index, body=req.body)
            else:
                response = responses[mid]
            _check(response)
            inputs = {name: results[dep] for name, dep in req.definition.inputs.items()}
            metric_context = {**req.context, "metric_inputs": inputs}
            results[mid] = req.module.normalize(req.definition, response, metric_context)
        except Exception as exc:
            raise RuntimeError(f"Metric {mid} failed: {exc}") from exc
        finally:
            if mid in results:
                emit(on_progress, "metrics", position + 1, total_metrics,
                     f"第 {position + 1}/{total_metrics} 个指标：{mid}")
    return results
