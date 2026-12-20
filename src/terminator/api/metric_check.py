"""按报告引用、上游依赖及索引中的实际字段路径预检指标。"""

from __future__ import annotations

from typing import Any

from terminator.config.profile import load_profile, metric_requirements_from_profile, report_spec_from_profile
from terminator.data.source import has_analysis, local


def _is_field_param(key: str) -> bool:
    return key == "field" or key.endswith("_field")


def _field_params(metric: dict[str, Any]) -> list[tuple[str, str]]:
    out: list[tuple[str, str]] = []
    for key, value in metric.items():
        if not _is_field_param(key):
            continue
        if isinstance(value, str) and value.strip():
            out.append((key, value.strip()))
    return out


def _referenced_metrics(profile: dict[str, Any]) -> dict[str, list[str]]:
    from terminator.config.fact_references import EXPLICIT_FIELDS, FINDING_FIELDS, OVERVIEW_REF, PROSE_SLOTS, parts
    from terminator.render.ledger_reconciliation import configured_control_metrics, sheet_bindings

    required = metric_requirements_from_profile(profile, include_reconciliation=False)
    used: dict[str, list[str]] = {mid: [] for mid in required.ids if mid}

    def add(mid, path):
        if isinstance(mid, str) and mid:
            paths = used.setdefault(mid, [])
            if path not in paths:
                paths.append(path)

    def touches(text, regex, location):
        if isinstance(text, str):
            for match in regex.finditer(text):
                mid, field, _ = parts(match)
                if mid in used:
                    add(mid, f"{location} / 字段「{field}」")

    def blocks(items, location):
        for index, block in enumerate(items, 1):
            if not isinstance(block, dict) or block.get("ledger_only"):
                continue
            kind = block.get("type", "table")
            title = f"「{block['title']}」" if block.get("title") else ""
            where = f"{location} / 第 {index} 块{title}"
            if kind == "row":
                blocks(block.get("blocks") or (), where)
            elif kind == "findings":
                for number, item in enumerate(block.get("items") or (), 1):
                    if isinstance(item, dict):
                        touches(item.get("text"), FINDING_FIELDS, f"{where} / 发现第 {number} 条")
            else:
                for key in PROSE_SLOTS.get(kind, ()):
                    touches(block.get(key), EXPLICIT_FIELDS, f"{where} / {dict(text='正文',lead='导语',note='注释',tail='收束段')[key]}")
                if (mid := block.get("aux_evidence_metric")) in used:
                    add(mid, f"{where} / 人工依据")

    try:
        chapters = report_spec_from_profile(profile).chapters
    except (AttributeError, KeyError, TypeError, ValueError):
        chapters = ()
    render = profile.get("render") or {}
    for mid, source in configured_control_metrics(render):
        add(mid, source)
    templates = render.get("content_templates") or {}
    section_templates = templates.get("sections") or {}
    for chapter in chapters:
        chapter_path = f"章节「{chapter.title}」"
        direct = set()
        for section in chapter.sections:
            section_path = f"{chapter_path} / 小节「{section.title}」"
            for mid in section.metrics:
                direct.add(mid)
                add(mid, section_path)
            spec = section_templates.get(section.id) or {}
            blocks(spec.get("blocks") or (), section_path)
            if isinstance(legacy := spec.get("findings"), dict):
                blocks([{**legacy, "type": "findings"}], section_path)
        for mid in required.by_chapter.get(chapter.id, ()):
            if mid in used and mid not in direct:
                add(mid, chapter_path)
        touches((templates.get("chapter_overviews") or {}).get(chapter.id), OVERVIEW_REF, f"{chapter_path} / 概要")

    for key, ledger in (render.get("ledgers") or {}).items():
        add(ledger.get("metric"), f"台账「{key}」")
    for (ledger, index), (metric, title, _) in sheet_bindings(render, validate_ids=False)[1].items():
        add(metric, f"台账「{ledger}」/ 工作表「{title}」(第 {index + 1} 张)")
    for ids, label in ((required.report, "报告级指标"), (required.narrative, "叙事指标")):
        for mid in ids:
            add(mid, label)

    definitions = {str(m["id"]): m for m in (profile.get("metrics") or {}).get("metrics", []) if m.get("id")}
    pending, visited = list(used), set()
    while pending:
        mid = pending.pop()
        if mid in visited:
            continue
        visited.add(mid)
        inputs = definitions.get(mid, {}).get("inputs") or {}
        if not isinstance(inputs, dict):
            continue
        for name, dep in inputs.items():
            if isinstance(dep, str) and dep in definitions:
                add(dep, f"指标「{mid}」/ 上游「{name}」")
                pending.append(dep)
    return used


def _collect_mapping_paths(
    properties: dict[str, Any], prefix: str = "", out: dict[str, str] | None = None
) -> dict[str, str]:
    if out is None:
        out = {}
    for name, spec in (properties or {}).items():
        if not isinstance(spec, dict):
            continue
        path = f"{prefix}{name}"
        if spec.get("type") or "properties" in spec:
            kind = str(spec.get("type") or "")
            out[path] = "text_with_fielddata" if kind == "text" and spec.get("fielddata") is True else kind
        for children in (spec.get("fields"), spec.get("properties")):
            if isinstance(children, dict):
                _collect_mapping_paths(children, f"{path}.", out)
    return out


def _es_mapping_fields(cfg: dict[str, Any], index: str) -> dict[str, str] | None:
    if not index:
        return None
    from terminator.data.es_client import create_es_client

    try:
        with create_es_client() as es:
            body = es.options(request_timeout=3, max_retries=0).indices.get_mapping(index=index)
    except Exception:
        return None
    fields: dict[str, str] = {}
    for payload in body.values():
        props = (payload.get("mappings") or {}).get("properties") or {}
        _collect_mapping_paths(props, out=fields)
    return fields


_TERMS_PARAMS = {
    "terms_distribution": {"field"},
    "terms_nested": {"field"},
    "nested_terms": {"outer_field", "inner_field"},
    "time_slot_distribution": {"weekday_field"},
    "period_summary": {"category_field", "l2_field", "theme_field", "province_field", "solve_field", "timely_field", "over24_field"},
}


def check_profile(profile_path: str | None = None) -> dict[str, Any]:
    cfg = load_profile(profile_path)
    data_cfg = cfg.get("data") or {}
    metrics_list = (cfg.get("metrics") or {}).get("metrics") or []
    by_id = {str(m.get("id")): m for m in metrics_list if m.get("id")}

    findings: list[dict[str, Any]] = []
    used = _referenced_metrics(cfg)
    from terminator.render.ledger_reconciliation import ReconciliationConfigurationError, plan_rules
    from terminator.render.xlsx_ledger import configured_route_names

    render = cfg.get("render") or {}
    try:
        plan_rules(render, by_id, configured_route_names(render))
    except ValueError as exc:
        findings.append({
            "kind": "invalid_reconciliation", "severity": "blocking",
            "target": exc.target if isinstance(exc, ReconciliationConfigurationError) else "数字勾稽",
            "message": str(exc),
            "where": [exc.where] if isinstance(exc, ReconciliationConfigurationError) else [],
            "fix": "在该工作表的数字勾稽配置中核对实际列、控制字段及独立来源",
        })

    missing_metrics = sorted(mid for mid in used if mid not in by_id)
    for mid in missing_metrics:
        findings.append(
            {
                "kind": "missing_metric",
                "severity": "blocking",
                "target": mid,
                "message": f"指标「{mid}」被引用了，但 metrics.yaml 里没有定义",
                "where": used[mid],
                "fix": "在「指标配置」里新建这个指标，或把引用改成已有的指标",
            }
        )

    for mid, metric in by_id.items():
        inputs = metric.get("inputs") or {}
        for key, upstream in (inputs.items() if isinstance(inputs, dict) else ()):
            if isinstance(upstream, str) and upstream and upstream not in by_id:
                findings.append(
                    {
                        "kind": "missing_upstream",
                        "severity": "blocking" if mid in used else "warning",
                        "target": mid,
                        "message": f"指标「{mid}」的 {key} 依赖「{upstream}」，但它没有定义",
                        "where": used.get(mid, []),
                        "fix": f"补上「{upstream}」，或改掉「{mid}」里的 {key} 指向",
                    }
                )

    index = str(data_cfg.get("es_index") or "")
    is_local = local(data_cfg)
    from pathlib import Path
    from terminator.api.mock_data import story_matches

    embedded = story_matches(cfg, Path(cfg.get("_dir") or ".").name)
    es_fields = None if is_local or embedded else _es_mapping_fields(data_cfg, index)
    declared = data_cfg.get("field_types") or {}
    if is_local or has_analysis(list(by_id.values())):
        from terminator.analysis.metrics._registry import metric_module
        from terminator.analysis.metrics._query_plan import build_metric_definitions
        from terminator.analysis.portable.legacy_scope import bind_scope
        from terminator.analysis.portable.query import bind
        from terminator.analysis.portable.runtime import (
            build_analysis, local_adapter_plan, local_support, record_scope, validate_local_fact_bindings,
        )
        from terminator.data import dataset

        active = dataset.versions(cfg["_dir"], data_cfg) if is_local else []
        for mid, metric in by_id.items():
            try:
                name = metric["module"]
                module = metric_module(name)
                adapted = None
                scoped = None
                if is_local:
                    local_support(name, metric.get("inputs"), module)
                    validate_local_fact_bindings(metric, by_id)
                    definition = build_metric_definitions([metric])[mid]
                    context = {"data_profile": data_cfg}
                    scoped = bind_scope(definition, context)
                    if scoped is None:
                        adapted = local_adapter_plan(definition, context)
                if scoped is not None:
                    fields = scoped.fields
                elif adapted is not None:
                    fields = adapted.fields
                elif is_local and hasattr(module, "record_collector"):
                    definition = build_metric_definitions([metric])[mid]
                    bound = record_scope(module, definition, {"data_profile": data_cfg})
                    fields = bound.fields | set(module.scan_fields(definition)).intersection(declared)
                elif callable(getattr(module, "build_analysis", None)):
                    definition = build_metric_definitions([metric])[mid]
                    analysis_context = {"data_profile": data_cfg}
                    spec = build_analysis(module, definition, analysis_context)
                    if spec is None:
                        continue
                    bound = bind(spec, analysis_context)
                    fields = bound.fields
                else:
                    continue
                if active and any(active[0].schema.get(k) != declared.get(k) for k in fields):
                    raise ValueError("本地数据版本的列结构有变化，请重新导入匹配的文件")
            except (KeyError, ValueError, TypeError) as exc:
                findings.append({"kind": "analysis", "severity": "blocking" if mid in used else "warning",
                                 "target": mid, "message": f"{mid}：{exc}", "where": used.get(mid, []),
                                 "fix": "核对指标字段与方案数据源"})

    checked_fields: dict[str, Any] = {
        "index": index,
        "esMappingAvailable": es_fields is not None,
        "declaredCount": len(declared),
    }

    if es_fields is None and not is_local and not embedded:
        findings.append(
            {
                "kind": "mapping_unavailable",
                "severity": "info",
                "target": index,
                "message": (
                    f"查不到索引「{index}」的字段表，字段引用这次没检查"
                    if index
                    else "方案没有配 es_index，字段引用这次没检查"
                ),
                "fix": "确认 ES 在跑、索引已建好，再回来看这一项",
            }
        )
    elif es_fields is not None:
        checked_fields["esFieldCount"] = len(es_fields)
        missing: dict[str, list[tuple[str, str]]] = {}
        for mid, metric in by_id.items():
            terms = _TERMS_PARAMS.get(metric.get("module"), set())
            for key, field in _field_params(metric):
                if field not in es_fields:
                    missing.setdefault(field, []).append((mid, key))
                elif key in terms and es_fields[field] == "text":
                    child = f"{field}.keyword"
                    suggestion = (f"改用索引中的「{child}」" if es_fields.get(child) == "keyword"
                                  else "请选择可聚合的字段，或联系部署方补充 keyword 映射")
                    findings.append({
                        "kind": "not_aggregatable", "severity": "blocking" if mid in used else "warning",
                        "target": field,
                        "message": f"{mid}.{key} 使用文本字段「{field}」直接聚合，默认未启用 Fielddata",
                        "where": used.get(mid, []),
                        "fix": suggestion,
                    })
        for field, refs in sorted(missing.items()):
            labels = [f"{mid}.{key}" for mid, key in refs[:5]]
            findings.append({
                "kind": "missing_field",
                "severity": "blocking" if any(mid in used for mid, _ in refs) else "warning",
                "target": field,
                "message": f"字段「{field}」在索引「{index}」里不存在，{len(refs)} 处引用："
                           + "、".join(labels) + ("…" if len(refs) > 5 else ""),
                "where": list(dict.fromkeys(f"指标「{mid}」/ 参数「{key}」/ {location}"
                    for mid, key in refs for location in used.get(mid, ())))[:50],
                "fix": "改掉这些指标里的字段参数，或把这一列补进导入",
            })

    blocking = [f for f in findings if f["severity"] == "blocking"]
    return {
        "ok": not blocking,
        "status": "blocked" if blocking else "incomplete" if es_fields is None and not is_local and not embedded else "passed",
        "checked": {
            "metrics": len(by_id),
            "referenced": len(used),
            "fields": checked_fields,
        },
        "findings": findings,
    }


def run_preflight(profile_path: str) -> dict[str, Any]:
    """The editor and formal runner report the same result without running analysis."""
    try:
        return check_profile(profile_path)
    except Exception:
        from terminator.logger import get_logger

        get_logger().exception("报告指标预检未完成")
        return {"ok": False, "status": "failed", "checked": {}, "findings": [{
            "kind": "check_failed", "severity": "info", "target": "指标预检",
            "message": "配置预检没有完成，本次不能确认指标绑定检查通过",
            "fix": "可先重新检查配置与数据源；正式任务不会把此状态记作通过",
        }]}
