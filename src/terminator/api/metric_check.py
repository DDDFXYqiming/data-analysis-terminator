"""按报告引用、上游依赖及索引中的实际字段路径预检指标。"""

from __future__ import annotations

from typing import Any

from terminator.config.profile import load_profile, load_report_spec
from terminator.data.source import has_analysis, local


def _is_field_param(key: str) -> bool:
    """这个参数的值是不是「字段名」。

    只认 `field` 和 `*_field` 两种形状 —— 和 `MetricCreator` 的
    `isFieldParam` 保持同一口径。

    **不认 `fields`（复数）**：那是个字段列表，元素可能含别名写法，这里的
    简单判断分不清，宁可漏检也不误报。
    """
    return key == "field" or key.endswith("_field")


def _field_params(metric: dict[str, Any]) -> list[tuple[str, str]]:
    """这个指标里哪些参数的值是字段名。只认单值，不猜数组。"""
    out: list[tuple[str, str]] = []
    for key, value in metric.items():
        if not _is_field_param(key):
            continue
        if isinstance(value, str) and value.strip():
            out.append((key, value.strip()))
    return out


def _referenced_metrics(profile: dict[str, Any], profile_path: str | None) -> dict[str, list[str]]:
    """报告里实际用到哪些指标，以及「谁在用」。

    返回 `{metric_id: [出处, ...]}`。出处写成「章节 X / 小节 Y」这种能直接
    点进去的说法，不是内部 id。
    """
    used: dict[str, list[str]] = {}

    def note(metric_id: str, where: str) -> None:
        if not metric_id:
            return
        used.setdefault(metric_id, []).append(where)

    try:
        spec = load_report_spec(profile_path)
    except Exception:  # noqa: BLE001 — 报告结构坏了由别的检查盯着
        spec = None

    if spec is not None:
        for chapter in spec.chapters:
            for section in chapter.sections:
                for mid in section.metrics:
                    note(mid, f"章节「{chapter.title}」/ 小节「{section.title}」")

    render = profile.get("render") or {}
    for ledger_id, spec_item in (render.get("ledgers") or {}).items():
        if isinstance(spec_item, dict):
            note(str(spec_item.get("metric") or ""), f"台账「{ledger_id}」")

    for mid in (profile.get("report") or {}).get("metrics") or ():
        note(str(mid), "报告级指标")

    # 只从使用中的指标出发。孤立指标引用错误仅作提示，环路不会重复遍历。
    definitions = {str(m["id"]): m for m in (profile.get("metrics") or {}).get("metrics", []) if m.get("id")}
    pending = list(used)
    while pending:
        mid = pending.pop()
        inputs = definitions.get(mid, {}).get("inputs") or {}
        if not isinstance(inputs, dict):
            continue
        for dep in inputs.values():
            if isinstance(dep, str) and dep in definitions and dep not in used:
                note(dep, f"指标「{mid}」的上游")
                pending.append(dep)
    return used


def _collect_mapping_paths(
    properties: dict[str, Any], prefix: str = "", out: dict[str, str] | None = None
) -> dict[str, str]:
    """保留多字段、对象和嵌套字段的完整路径。"""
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
    """读 ES 索引的真实字段路径与类型。读不到返回 None（**不是空字典**）。

    区分这两者很重要：「索引里一个字段都没有」和「查不到索引」是两件事，
    后者不该被当成前者去报「所有字段都缺失」。
    """
    if not index:
        return None
    # 预检和实际执行共用部署方的 ES 客户端，不向可编辑配置中的地址发请求。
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


# 只检查确实把参数传给 terms 的模块。全文读取和 _source 取值不要求可聚合。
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
    used = _referenced_metrics(cfg, profile_path)

    # ---- 1. 被引用的指标存不存在 ----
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

    # ---- 2. 上游依赖 ----
    for mid, metric in by_id.items():
        for key, upstream in (metric.get("inputs") or {}).items():
            if isinstance(upstream, str) and upstream and upstream not in by_id:
                findings.append(
                    {
                        "kind": "missing_upstream",
                        "severity": "blocking" if mid in used else "warning",
                        "target": mid,
                        "message": f"指标「{mid}」的 {key} 依赖「{upstream}」，但它没有定义",
                        "fix": f"补上「{upstream}」，或改掉「{mid}」里的 {key} 指向",
                    }
                )

    # ---- 3. 字段引用 ----
    index = str(data_cfg.get("es_index") or "")
    is_local = local(data_cfg)
    es_fields = None if is_local else _es_mapping_fields(data_cfg, index)
    declared = data_cfg.get("field_types") or {}
    if is_local or has_analysis(list(by_id.values())):
        from terminator.analysis.metrics._registry import metric_module
        from terminator.analysis.metrics._query_plan import build_metric_definitions
        from terminator.analysis.portable.query import bind
        from terminator.analysis.portable.runtime import build_analysis, local_support
        from terminator.data import dataset

        active = dataset.versions(cfg["_dir"], data_cfg) if is_local else []
        for mid, metric in by_id.items():
            try:
                name = metric["module"]
                if is_local:
                    local_support(name, metric.get("inputs"), metric_module(name))
                module = metric_module(name)
                if callable(getattr(module, "build_analysis", None)):
                    definition = build_metric_definitions([metric])[mid]
                    analysis_context = {"data_profile": data_cfg}
                    spec = build_analysis(module, definition, analysis_context)
                    if spec is None:
                        continue
                    bound = bind(spec, analysis_context)
                    if active and any(active[0].schema.get(k) != declared.get(k) for k in bound.fields):
                        raise ValueError("本地数据版本的列结构有变化，请重新导入匹配的文件")
            except (KeyError, ValueError, TypeError) as exc:
                findings.append({"kind": "analysis", "severity": "blocking" if mid in used else "warning",
                                 "target": mid, "message": f"{mid}：{exc}", "fix": "核对指标字段与方案数据源"})

    checked_fields: dict[str, Any] = {
        "index": index,
        "esMappingAvailable": es_fields is not None,
        "declaredCount": len(declared),
    }

    if es_fields is None and not is_local:
        # 查不到 mapping 时**不报字段缺失** —— 那会变成「全都缺」的假警报。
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
                "fix": "改掉这些指标里的字段参数，或把这一列补进导入",
            })

    blocking = [f for f in findings if f["severity"] == "blocking"]
    return {
        "ok": not blocking,
        "checked": {
            "metrics": len(by_id),
            "referenced": len(used),
            "fields": checked_fields,
        },
        "findings": findings,
    }
