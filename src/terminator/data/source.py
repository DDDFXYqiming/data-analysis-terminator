from __future__ import annotations

from typing import Any


def engine_of(data: dict[str, Any]) -> str:
    engine = data.get("engine", "elasticsearch")
    if data.get("connected_read_only") is True:
        from terminator.config.settings import get_settings

        if engine != "elasticsearch" or not data.get("es_index") or get_settings().es_profile_bind_index != data["es_index"]:
            raise ValueError("部署未授权读取此连接索引。请返回原方案或请部署管理员核对连接范围。")
    if engine not in ("elasticsearch", "duckdb"):
        raise ValueError("不支持此计算引擎，请核对方案的数据源")
    if engine == "duckdb" and data.get("es_index"):
        raise ValueError("本地数据集不能同时指定 ES 索引")
    if engine == "elasticsearch" and data.get("dataset_id"):
        raise ValueError("含有本地数据集标识，不能改用 ES")
    return engine


def local(data: dict[str, Any]) -> bool:
    return engine_of(data) == "duckdb"


def has_analysis(metrics: list[dict]) -> bool:
    from terminator.analysis.metrics._registry import get_metric_modules

    modules = get_metric_modules()
    return any(callable(getattr(modules.get(m["module"]), "build_analysis", None))
               for m in metrics if isinstance(m, dict) and isinstance(m.get("module"), str))


def requires_real(profile: dict[str, Any]) -> bool:
    data = profile.get("data") or {}
    metrics = (profile.get("metrics") or {}).get("metrics") or []
    material = any(isinstance(m, dict) and (m.get("module") == "auxiliary_evidence"
                   or m.get("module") == "history_compare" and m.get("history_evidence_source")
                   or m.get("module") == "topic_facts" and m.get("topic_review_exact_members") is True
                   or m.get("module") == "duplicate_groups" and (
                       m.get("duplicate_exact_diagnostics") is True or m.get("duplicate_similar_summary_only") is True))
                   for m in metrics)
    return local(data) or bool(data.get("portable") or data.get("row_filters") or material) or has_analysis(metrics)


def portable_import(data: dict[str, Any]) -> bool:
    return local(data) or bool(data.get("portable"))
