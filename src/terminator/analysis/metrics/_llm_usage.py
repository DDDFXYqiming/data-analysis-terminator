from __future__ import annotations

from typing import Any


def metric_uses_llm(metric: dict[str, Any]) -> bool:
    """模块声明优先。可选增强按 normalize 的实际开关判断。"""
    from terminator.analysis.metrics._registry import metric_module
    from terminator.analysis.metrics.standalone.configurable_daily_common import as_bool

    name = metric.get("module")
    if not isinstance(name, str) or not name.strip():
        raise ValueError("metric.module 必填")
    if getattr(metric_module(name), "REQUIRES_LLM", False):
        return True
    if name == "auxiliary_evidence":
        return metric.get("evidence_model") is True
    if name in ("anomaly_province", "summary_overall_analysis"):
        return as_bool(metric.get("llm_enabled", False))
    if name == "daily_two_chapter_summary":
        return any(as_bool(metric.get(key, False)) for key in ("llm_enrich", "overall_llm_enrich", "quote_llm"))
    if name == "daily_top_problems":
        return as_bool(metric.get("llm_enrich", False))
    if name == "configurable_daily_overall":
        cfg = metric.get("overall_llm") or {}
        return bool(cfg.get("prompt")) and as_bool(cfg.get("enabled", True))
    if name == "configurable_ranked_group":
        return (
            as_bool(metric.get("llm_enrich", False))
            and as_bool((metric.get("group") or {}).get("llm_enrich", True))
            and bool((metric.get("row_llm") or {}).get("prompt"))
        )
    if name == "topic_hotspots":
        return bool(str(metric.get("meaning_prompt") or "").strip())
    if name == "duplicate_groups":
        from terminator.analysis.metrics.standalone.duplicate_intake import enabled as intake_enabled
        from terminator.analysis.metrics.standalone.similar_review import enabled

        if enabled(metric) or intake_enabled(metric):
            return False
        return bool(metric.get("meaning_prompt")) or metric.get("reason_prompt") not in (None, "")
    return False
