from __future__ import annotations

import time
from contextlib import closing
from functools import partial
from pathlib import Path
from typing import Any

from terminator.analysis.portable.derived import DERIVED, LOCAL_FACTS_ONLY
from terminator.analysis.portable.legacy import LOCAL_ADAPTERS
from terminator.analysis.portable import legacy_scope
from terminator.analysis.portable.query import Query, bind, primary_query
from terminator.data import dataset
from terminator.data.source import engine_of
from terminator.logger import get_logger

logger = get_logger()


def build_analysis(module: Any, definition: Any, context: dict[str, Any]):
    """Build the same portable plan for execution and profile preflight."""
    if getattr(module, "ANALYSIS_NEEDS_CONTEXT", False):
        return module.build_analysis(definition, context)
    return module.build_analysis(definition)


def execution_kind(name: str, module: Any) -> str:
    if callable(getattr(module, "build_analysis", None)) or callable(getattr(module, "record_collector", None)):
        return "portable"
    return "derived" if name in DERIVED else "elasticsearch"


def engine_support(name: str, module: Any) -> dict[str, dict[str, str]]:
    """Declaration for catalog consumers; actual plan binding still checks the fields and scope."""
    kind = execution_kind(name, module)
    direct_local = getattr(module, "DIRECT_LOCAL_ACCESS", False)
    needs_inputs = kind == "derived" and not getattr(module, "CONSTANT_EXPRESSION", False) and not direct_local
    upstream = {"state": "needs_binding", "reason": "需要绑定完整的上游结果"}
    elastic = {"state": "direct", "reason": ""}
    if direct_local:
        elastic = {"state": "unavailable", "reason": "只支持本地 DuckDB 数据源"}
    elif needs_inputs:
        elastic = {"state": "conditional", "reason": "必须按模块配置提供适用的上游或已明确输入"}
    if name in LOCAL_ADAPTERS:
        duck = {"state": "conditional", "reason": LOCAL_ADAPTERS[name].note}
    elif legacy_scope.note(name):
        duck = {"state": "conditional", "reason": legacy_scope.note(name)}
    elif name in LOCAL_FACTS_ONLY:
        duck = {"state": "needs_binding", "reason": "本地先绑定同范围的主题事实；不会运行模型或额外读取原文"}
    elif needs_inputs:
        duck = upstream
    elif kind in ("portable", "derived"):
        duck = {"state": "direct", "reason": ""}
    elif name == "stats_range":
        duck = {"state": "unavailable", "reason": "旧版 Elasticsearch 的浮点尾差可能翻转贴线阈值，本地不自动复用。可另配通用聚合对账，不等于自动迁移",
                "alternative": "aggregate"}
    else:
        duck = {"state": "unavailable", "reason": "需要 Elasticsearch，当前方案使用本地文件"}
    return {"duckdb": duck, "elasticsearch": elastic}


def local_support(name: str, inputs: dict | None, module: Any) -> None:
    support = engine_support(name, module)["duckdb"]
    if support["state"] == "unavailable":
        raise ValueError(f"模块「{name}」{support['reason']}。不能自动转换统计口径")
    if name in LOCAL_FACTS_ONLY and set(inputs or {}) != {"facts"}:
        raise ValueError(f"模块「{name}」本地只接受一项绑定：完整的 facts 主题事实")
    if support["state"] == "needs_binding" and not inputs:
        raise ValueError(f"模块「{name}」需要指定上游结果，当前方案使用本地文件。请先配置上游指标")


def validate_local_fact_bindings(metric: dict, definitions: dict[str, dict]) -> None:
    """Reuse the catalog's fact identifier checks, without tightening old ES profiles."""
    if metric["module"] not in LOCAL_FACTS_ONLY:
        return
    from terminator.analysis.metrics.result_contract import check_facts

    check_facts(metric, definitions)
    if str(metric.get("meaning_prompt") or "").strip():
        raise ValueError("本地主题事实路径不会将原文发送给模型；请清除含义生成提示并保留人工释义")


def local_adapter_plan(definition, context: dict[str, Any]) -> Query | None:
    adapter = LOCAL_ADAPTERS.get(definition.module)
    if not adapter:
        return None
    params = definition.params
    raw_keys = ("query", "filter") if definition.module == "filters" else ("query", "filter", "filters")
    if any(key in params and params[key] is not None for key in raw_keys):
        raise ValueError("本地旧版指标不支持附加原生筛选，请在通用聚合中明确配置")
    spec = adapter.plan(adapter.prepare(definition, context) if adapter.prepare else params)
    calendar = definition.module in {"date_histogram", "monthly_comparison"}
    if calendar and context["data_profile"].get("timezone") not in (None, "", "UTC", "+00:00", "-00:00"):
        raise ValueError("本地旧直方图仅支持 UTC 范围，不会静默改动方案时区；请改用连续周期并核对时区")
    if definition.module == "terms_distribution":
        kind = (context["data_profile"].get("field_types") or {}).get(spec.dimensions[0].field)
        if kind not in {"string", "keyword", "integer"}:
            raise ValueError("本地旧版分组只支持声明为单值文本或整数的字段；其他类型请配置通用聚合")
    # The original canonical context is used to reject raw DSL. “All” only drops
    # temporal bounds: explicit row-level restrictions still apply in bind().
    return bind(spec, context, all_periods=definition.params.get("scope") == "all")


def record_scope(module, definition, context: dict) -> Query:
    types = context["data_profile"].get("field_types") or {}
    required = {module.required_scan_field(definition)}
    required.update(v for k, v in definition.params.items() if k.endswith("_field"))
    for field in required:
        if field not in types:
            raise ValueError(f"指标 {definition.id} 的明细字段「{field}」没有声明类型")
    return primary_query(context, all_periods=definition.params.get("scope") == "all")


def record_pages(scope, context, fields, *, exact_total=False):
    engine = engine_of(context["data_profile"])
    if engine == "duckdb":
        from terminator.analysis.portable.duckdb import record_pages as pages

        return pages(scope, context["snapshot"], fields, exact_total=exact_total)
    raise ValueError(f"引擎 {engine} 不支持明细读取")


def open_executor(stack, context: dict, index: str, *, snapshot=None):
    engine = engine_of(context["data_profile"])
    if engine == "duckdb":
        from terminator.analysis.portable.duckdb import execute

        snap = context["snapshot"]
        conn = stack.enter_context(closing(dataset.connect(snap.path)))
        return partial(execute, snap=snap, connection=conn)
    if engine == "elasticsearch":
        from terminator.analysis.portable.elasticsearch import ElasticAnalysis

        engine = ElasticAnalysis(snapshot.client if snapshot is not None else context["es"], index, snapshot=snapshot)
        capture = context.get("archive_order_capture")
        index_verified = bool(capture and index == capture.grant.index and capture.accepts(engine))
        executor = stack.enter_context(engine)
        if not index_verified:
            return executor.execute

        def execute(query, mid):
            result = executor.execute(query, mid)
            try:
                capture.observe(executor, query, mid, result, index_verified)
            except Exception:  # This optional proof must not affect a valid formal metric.
                pass
            return result

        return execute
    raise ValueError(f"没有可用的分析引擎：{engine}")


def run(query: Query, mid: str, context: dict[str, Any]) -> dict[str, Any]:
    engine = engine_of(context["data_profile"])
    started = time.monotonic()
    result = context["execute_analysis"](query, mid)
    logger.info("analysis metric=%s engine=%s version=%s matched=%d groups=%d returned=%d ms=%d",
                mid, engine, result.get("version"), result["total"], result["groups"], len(result["items"]),
                (time.monotonic() - started) * 1000)
    return result


def pin(context: dict[str, Any]) -> dict[str, Any]:
    data = context.get("data_profile") or {}
    if engine_of(data) != "duckdb":
        return context
    snapshot = context.get("snapshot") or dataset.current(Path(context["profile_path"]), data)
    if snapshot.dataset != data.get("dataset_id"):
        raise ValueError("当前数据集与分析版本不符，请重新运行")
    from terminator.data.link_sources import auxiliary_current

    auxiliary = context.get("aux_snapshot")
    if "aux_snapshot" not in context and context.get("profile_path"):
        auxiliary = auxiliary_current(Path(context["profile_path"]), data)
    return {**context, "snapshot": snapshot, "aux_snapshot": auxiliary, "es": None}


def order_evidence_checkpoint(grant, cached, metrics):
    """Do not mix a stale dependent formula or unrelated cached report inputs with the proof."""
    if not cached:
        return True
    allowed = {grant.metric}
    for metric in metrics:
        if (metric.get("module") == "metric_formula"
                and metric.get("inputs") == {"complaints": grant.metric, "valid": grant.metric}):
            allowed.add(metric["id"])
    return set(cached) <= allowed
