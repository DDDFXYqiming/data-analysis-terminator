from __future__ import annotations

import time
from pathlib import Path
from typing import Any

from terminator.analysis.portable.derived import DERIVED
from terminator.analysis.portable.query import Query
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
    if callable(getattr(module, "build_analysis", None)):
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


def run(query: Query, mid: str, context: dict[str, Any]) -> dict[str, Any]:
    engine = engine_of(context["data_profile"])
    started = time.monotonic()
    if engine == "duckdb":
        from terminator.analysis.portable.duckdb import execute

        snap = context["snapshot"]
        result = execute(query, mid, snap)
    else:
        result = context["engine_session"].execute(query, mid)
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
