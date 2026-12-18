from __future__ import annotations

import time
from contextlib import closing
from functools import partial
from pathlib import Path
from typing import Any

from terminator.analysis.portable.derived import DERIVED
from terminator.analysis.portable.query import Query, primary_query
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


def local_support(name: str, inputs: dict | None, module: Any) -> None:
    kind = execution_kind(name, module)
    if kind == "portable" or kind == "derived" and (inputs or getattr(module, "CONSTANT_EXPRESSION", False)
                                                   or getattr(module, "DIRECT_LOCAL_ACCESS", False)):
        return
    if kind == "derived":
        raise ValueError(f"模块「{name}」需要指定上游结果，当前方案使用本地文件。请先配置上游指标")
    raise ValueError(f"模块「{name}」需要 Elasticsearch，当前方案使用本地文件。请改用通用聚合指标")


def record_scope(module, definition, context: dict) -> Query:
    types = context["data_profile"].get("field_types") or {}
    required = {module.required_scan_field(definition)}
    required.update(v for k, v in definition.params.items() if k.endswith("_field"))
    for field in required:
        if field not in types:
            raise ValueError(f"指标 {definition.id} 的明细字段「{field}」没有声明类型")
    return primary_query(context, all_periods=definition.params.get("scope") == "all")


def record_pages(scope, context, fields):
    engine = engine_of(context["data_profile"])
    if engine == "duckdb":
        from terminator.analysis.portable.duckdb import record_pages as pages

        return pages(scope, context["snapshot"], fields)
    raise ValueError(f"引擎 {engine} 不支持明细读取")


def open_executor(stack, context: dict, index: str):
    engine = engine_of(context["data_profile"])
    if engine == "duckdb":
        from terminator.analysis.portable.duckdb import execute

        snap = context["snapshot"]
        conn = stack.enter_context(closing(dataset.connect(snap.path)))
        return partial(execute, snap=snap, connection=conn)
    if engine == "elasticsearch":
        from terminator.analysis.portable.elasticsearch import ElasticAnalysis

        executor = stack.enter_context(ElasticAnalysis(context["es"], index))
        from terminator.report_es_archive import active_capture

        capture = active_capture()
        if capture is None:
            return executor.execute

        def run(query, mid):
            result = executor.execute(query, mid)
            capture.observe(executor, query, mid, result)
            return result

        return run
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
