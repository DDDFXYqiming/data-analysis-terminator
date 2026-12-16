from __future__ import annotations

from typing import Any


def engine_of(data: dict[str, Any]) -> str:
    engine = data.get("engine", "elasticsearch")
    if engine not in ("elasticsearch", "duckdb"):
        raise ValueError("不支持此计算引擎，请核对方案的数据源")
    if engine == "duckdb" and data.get("es_index"):
        raise ValueError("本地数据集不能同时指定 ES 索引")
    if engine == "elasticsearch" and data.get("dataset_id"):
        raise ValueError("含有本地数据集标识，不能改用 ES")
    return engine


def local(data: dict[str, Any]) -> bool:
    return engine_of(data) == "duckdb"


def requires_real(profile: dict[str, Any]) -> bool:
    data = profile.get("data") or {}
    return local(data) or bool(data.get("portable")) or any(
        m.get("module") == "aggregate" for m in (profile.get("metrics") or {}).get("metrics", [])
        if isinstance(m, dict)
    )


def portable_import(data: dict[str, Any]) -> bool:
    return local(data) or bool(data.get("portable"))
