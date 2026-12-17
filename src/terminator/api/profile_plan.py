from __future__ import annotations

import re
from collections.abc import Iterable
from pathlib import Path
from typing import Any

from terminator.api.fields_io import FIELD_TYPES
from terminator.api.metric_plan import valid_reference, validate_metric_plan

#: 与创建端点逐字一致的名称规则：小写字母/数字/下划线/连字符，
#: 首字符必须是字母或下划线，长度 2-49。名称要能安全地当 URL 段和 YAML 键。
PROFILE_NAME_RE = re.compile(r"^[a-z_][a-z0-9_-]{1,48}$")

NAME_HINT = "名称只能用小写字母、数字、下划线、连字符，长度 2-49，且不能以数字或连字符开头"

_FIELD_TYPES = frozenset(FIELD_TYPES) | {"empty"}
_ROLES = frozenset({"display", "calculate"})

#: 不绑指标的块：正文、核心发现（每项自己带 metric）、图（走文件路径）。
_NO_METRIC_BLOCKS = frozenset({"text", "findings", "catalog", "figure"})

_RENDERERS: set[str] | None = None


def known_renderers() -> set[str]:
    """渲染器白名单**来自渲染侧那张注册表**，不另抄一份。

    抄一份的后果是两边迟早不一致：这边放行的 renderer 在那边落到
    `render_placeholder`，产物里整节变成「占位渲染器」而没有任何报错。
    """
    global _RENDERERS
    if _RENDERERS is None:
        from terminator.render.markdown import _import_renderers

        _RENDERERS = set(_import_renderers())
    return _RENDERERS


def _finding(kind: str, where: str | None, hint: str) -> dict[str, Any]:
    return {"kind": kind, "where": where, "hint": hint}


def format_findings(findings: Iterable[dict[str, Any]], limit: int = 5) -> str:
    """把 findings 拼成一句能直接给用户看的话（创建失败时的 400 正文）。"""
    items = list(findings)
    detail = "；".join(
        "%s%s" % (("%s：" % f["where"]) if f.get("where") else "", f.get("hint") or f.get("kind"))
        for f in items[:limit]
    )
    return "设计未通过校验（%d 处）：%s" % (len(items), detail)


def _normalize_fields(raw: Any, findings: list[dict[str, Any]]) -> list[dict[str, str]]:
    """把 `fields` 收成 `{name, type, role, alias?}`，顺便记下明显的问题。

    类型/用途不认识时仍然收下（用安全默认值），因为后面 `selected_fields`
    才是权威 —— 让用户可以一次看到所有问题，而不是改一个报一个。
    """
    if raw is None:
        return []
    if not isinstance(raw, list):
        findings.append(_finding("bad_payload", "fields", "fields 必须是数组"))
        return []

    out: list[dict[str, str]] = []
    seen: set[str] = set()
    for index, item in enumerate(raw):
        where = "fields[%d]" % index
        if not isinstance(item, dict):
            findings.append(_finding("bad_payload", where, "字段必须是对象"))
            continue
        name = item.get("name")
        if not valid_reference(name):
            findings.append(_finding("missing_field_name", where, "字段名必须是非空字符串且首尾不能有空格"))
            continue
        if name in seen:
            findings.append(_finding("duplicate_field", where, "字段名重复：%s" % name))
            continue
        seen.add(name)

        kind = item.get("type")
        if not isinstance(kind, str) or kind not in _FIELD_TYPES:
            findings.append(
                _finding(
                    "bad_field_type",
                    where,
                    "字段 %s 的 type「%s」不认识。可选（与字段页一致）："
                    "文本 string/keyword/text、数值 number/integer/float、"
                    "时间 datetime/date、其他 boolean/string_list"
                    % (name, kind),
                )
            )
            kind = "string"
        if kind == "empty":
            kind = "string"
        role = item.get("role", "display")
        if not isinstance(role, str) or role not in _ROLES:
            findings.append(
                _finding(
                    "bad_field_role",
                    where,
                    "字段 %s 的 role「%s」不认识，只能是 display 或 calculate" % (name, role),
                )
            )
            role = "display"

        entry = {"name": name, "type": kind, "role": role}
        alias = item.get("alias")
        if alias is not None and not isinstance(alias, str):
            findings.append(_finding("bad_payload", where + ".alias", "来源表头必须是字符串"))
            alias = None
        alias = (alias or "").strip()
        if alias:
            entry["alias"] = alias
        out.append(entry)

    # 别名方向是「原始表头 → 字段名」（和 `data.field_aliases` 一致）。
    # 两列指向同一个表头时，导入只会填其中一列，另一列悄悄变空。
    used: dict[str, str] = {}
    for field in out:
        key = field.get("alias") or field["name"]
        if key in used:
            findings.append(
                _finding(
                    "duplicate_alias",
                    "fields",
                    "两列指向同一个表头「%s」：%s / %s" % (key, used[key], field["name"]),
                )
            )
        used[key] = field["name"]
    return out


def _check_structure(
    raw: dict[str, Any], metric_ids: set[str], findings: list[dict[str, Any]]
) -> dict[str, dict[str, Any]]:
    """校验章节树与块，返回「小节 id → 小节配置」。"""
    chapters = raw.get("chapters")
    declared: dict[str, dict[str, Any]] = {}

    if chapters is not None and not isinstance(chapters, list):
        findings.append(_finding("bad_payload", "chapters", "chapters 必须是数组"))
        chapters = []
    chapter_ids: set[str] = set()
    for index, chapter in enumerate(chapters or []):
        where = "chapters[%d]" % index
        if not isinstance(chapter, dict):
            findings.append(_finding("bad_payload", where, "章节必须是对象"))
            continue
        cid = chapter.get("id")
        if type(chapter.get("number", index + 1)) is not int:
            findings.append(_finding("bad_number", where + ".number", "章节序号请使用整数，如 1、2"))
        if not valid_reference(cid):
            findings.append(_finding("missing_chapter_id", where + ".id", "章节 id 必须是非空字符串且首尾不能有空格"))
            continue
        if cid in chapter_ids:
            findings.append(_finding("duplicate_chapter", where, "章节 id 重复"))
        chapter_ids.add(cid)
        if not str(chapter.get("title") or "").strip():
            findings.append(
                _finding("missing_chapter_title", where, "章节缺少标题 —— 渲染出来是一行空标题")
            )
        sections = chapter.get("sections")
        if not isinstance(sections, list) or not sections:
            findings.append(
                _finding("empty_chapter_sections", where, "章节 %s 没有小节" % (cid or where))
            )
            continue
        for sindex, section in enumerate(sections):
            swhere = "%s.sections[%d]" % (where, sindex)
            if not isinstance(section, dict):
                findings.append(_finding("bad_payload", swhere, "小节必须是对象"))
                continue
            sid = section.get("id")
            if not valid_reference(sid):
                findings.append(_finding("missing_section_id", swhere + ".id", "小节 id 必须是非空字符串且首尾不能有空格"))
                continue
            if sid in declared:
                findings.append(_finding("duplicate_section_id", swhere, "小节 id 重复：%s" % sid))
                continue
            declared[sid] = section

            renderer = section.get("renderer")
            if not renderer:
                findings.append(
                    _finding(
                        "missing_renderer",
                        swhere,
                        "小节 %s 缺少 renderer（缺了会渲染成「占位渲染器」）" % sid,
                    )
                )
            elif not isinstance(renderer, str) or renderer not in known_renderers():
                findings.append(
                    _finding(
                        "bad_renderer",
                        swhere,
                        "小节 %s 的 renderer「%s」不存在，可用：%s"
                        % (sid, renderer, "、".join(sorted(known_renderers()))),
                    )
                )

            mids = section.get("metrics")
            if not isinstance(mids, list):
                findings.append(
                    _finding("bad_payload", swhere, "小节 %s 的 metrics 必须是数组" % sid)
                )
                mids = []
            for pos, mid in enumerate(mids):
                if not valid_reference(mid) or mid not in metric_ids:
                    findings.append(
                        _finding("unknown_metric", f"{swhere}.metrics[{pos}]", "小节 %s 引用了不存在的指标 %s" % (sid, mid))
                    )
    return declared


def _check_binding(metric, location, metric_ids, allowed, sid, findings):
    if not valid_reference(metric) or metric not in metric_ids:
        findings.append(_finding("unknown_block_metric", location, f"块引用了不存在的指标 {metric}"))
    elif metric not in allowed:
        findings.append(_finding("unbound_block_metric", location, f"请把指标 {metric} 加入小节 {sid} 的 metrics"))


_TREND_TABLES = {
    "series_rows": {"month", "group", "count", "share_pct", "rank"},
    "growth_top_rows": {"key", "previous", "count", "growth_pct"},
    "growth_rows": {"key", "previous", "count", "growth_pct"},
}


def _check_trend_table(block, definition, where, findings):
    rows = block.get("rows")
    if rows is None:
        return
    if not valid_reference(rows) or rows not in {*_TREND_TABLES, "rows", "group_summary_rows", "anomaly_rows"}:
        findings.append(_finding("bad_rows", where + ".rows", "请指定趋势明细，如按月汇总 rows、分组 series_rows 或增幅排行 growth_top_rows"))
        return
    if rows not in _TREND_TABLES:
        return
    if not valid_reference(definition.get("group_field")):
        findings.append(_finding("missing_field", where + ".metric", "分组趋势和增长排行需要在指标中指定 group_field"))
    columns = block.get("columns")
    if columns is None:
        return
    if not isinstance(columns, list):
        findings.append(_finding("bad_column", where + ".columns", "columns 必须是列数组"))
        return
    for index, col in enumerate(columns):
        key = col.get("key") if isinstance(col, dict) else None
        if not valid_reference(key) or key not in _TREND_TABLES[rows]:
            choices = "、".join(sorted(_TREND_TABLES[rows]))
            findings.append(_finding("bad_column", f"{where}.columns[{index}].key", f"{rows} 的可用列为 {choices}"))


def _check_blocks(
    raw: dict[str, Any],
    declared: dict[str, dict[str, Any]],
    metric_ids: set[str],
    findings: list[dict[str, Any]],
) -> None:
    """校验小节的块：每块绑的指标要存在，而且被本节 `metrics` 引用。"""
    sections = raw.get("sections")
    if sections is not None and not isinstance(sections, dict):
        findings.append(_finding("bad_payload", "sections", "sections 必须是对象（键是小节 id）"))
        return
    from terminator.config.profile import section_renderer
    from terminator.render.table_section import TABLE_BLOCK_TYPES
    from terminator.render.table_rows import row_predicate

    definitions = {m.get("id"): m for m in raw.get("metrics") or []
               if isinstance(m, dict) and isinstance(m.get("id"), str)}
    for sid, body in (sections or {}).items():
        where = "sections.%s" % sid
        if sid not in declared:
            findings.append(
                _finding(
                    "unknown_section",
                    where,
                    "sections 里的 %s 没有对应小节 —— 这些块不会被渲染" % sid,
                )
            )
            continue
        if not isinstance(body, dict):
            findings.append(_finding("bad_payload", where, "小节配置必须是对象"))
            continue
        blocks = body.get("blocks")
        if blocks is None:
            continue
        if not isinstance(blocks, list):
            findings.append(_finding("bad_payload", where, "blocks 必须是数组"))
            continue

        renderer = section_renderer(declared[sid], body)
        allowed = {mid for mid in declared[sid]["metrics"] if valid_reference(mid)}

        for bindex, block in enumerate(blocks):
            bwhere = "%s.blocks[%d]" % (where, bindex)
            if not isinstance(block, dict):
                findings.append(_finding("bad_payload", bwhere, "块必须是对象"))
                continue
            kind = block.get("type", "table")
            if renderer == "table_section":
                if not isinstance(kind, str) or kind not in TABLE_BLOCK_TYPES:
                    findings.append(_finding("bad_block_type", bwhere + ".type", f"table_section 不支持内容块 {kind}，可用类型为 {', '.join(sorted(TABLE_BLOCK_TYPES))}"))
                    continue
            if kind == "row":
                children = block.get("blocks")
                ratios = block.get("ratios")
                if not isinstance(children, list) or len(children) < 2:
                    findings.append(_finding("bad_payload", bwhere + ".blocks", "并排组必须包含至少两个块"))
                    continue
                if ratios is not None and (not isinstance(ratios, list) or len(ratios) != len(children)):
                    findings.append(_finding("bad_payload", bwhere + ".ratios", "ratios 数量必须与并排块数量一致"))
                for child_index, child in enumerate(children):
                    child_where = f"{bwhere}.blocks[{child_index}]"
                    if not isinstance(child, dict):
                        findings.append(_finding("bad_payload", child_where, "并排块必须是对象"))
                        continue
                    child_kind = child.get("type", "table")
                    if child_kind == "row":
                        findings.append(_finding("bad_block_type", child_where + ".type", "并排组里不能再嵌套并排组"))
                        continue
                    if renderer == "table_section" and child_kind not in TABLE_BLOCK_TYPES:
                        findings.append(_finding("bad_block_type", child_where + ".type", f"table_section 不支持内容块 {child_kind}"))
                        continue
                    child_metric = child.get("metric")
                    if child_metric:
                        _check_binding(child_metric, child_where + ".metric", metric_ids, allowed, sid, findings)
                    elif child_kind not in _NO_METRIC_BLOCKS:
                        findings.append(_finding("missing_block_metric", child_where, f"{child_kind} 块没有绑指标，渲染出来是空的"))
                continue
            if "row_filter" in block:
                try:
                    if kind != "table" or block.get("nested"):
                        raise ValueError("row_filter 仅支持普通 table 块")
                    row_predicate(block["row_filter"])
                except ValueError as exc:
                    findings.append(_finding("bad_row_filter", bwhere + ".row_filter", str(exc)))
            metric = block.get("metric")
            if kind in ("findings", "catalog"):
                items = block.get("items", [])
                if not isinstance(items, list):
                    findings.append(_finding("bad_payload", bwhere + ".items", "items 必须是数组"))
                    continue
                for i, item in enumerate(items):
                    path = f"{bwhere}.items[{i}]"
                    if not isinstance(item, dict):
                        findings.append(_finding("bad_payload", path, "内容项必须是对象"))
                    elif "metric" in item:
                        _check_binding(item["metric"], path + ".metric", metric_ids, allowed, sid, findings)
            if metric is None or metric == "":
                if not isinstance(kind, str) or kind not in _NO_METRIC_BLOCKS:
                    findings.append(_finding("missing_block_metric", bwhere, f"{kind} 块没有绑指标，渲染出来是空的"))
                continue
            _check_binding(metric, bwhere + ".metric", metric_ids, allowed, sid, findings)
            if not valid_reference(metric):
                continue
            definition = definitions.get(metric, {})
            module = definition.get("module")
            if module == "trend_stats" and kind == "table":
                _check_trend_table(block, definition, bwhere, findings)
            if module == "count_total":
                if kind == "table":
                    findings.append(_finding(
                        "bad_block_type", bwhere + ".type",
                        'count_total 返回单个总数，没有表格行。请用 type="fields"，items=[{"key":"total","label":"总数","format":"int"}]',
                    ))
                elif kind == "fields":
                    items = block.get("items")
                    if not isinstance(items, list) or not items or any(
                        not isinstance(item, dict) or item.get("key") != "total" for item in items
                    ):
                        findings.append(_finding("bad_field_item", bwhere + ".items", 'count_total 的 items 请用 [{"key":"total","label":"总数","format":"int"}]'))
            if module == "terms_distribution" and kind == "table":
                if block.get("rows") not in (None, "items"):
                    findings.append(_finding("bad_rows", bwhere + ".rows", 'terms_distribution 表格的 rows 应为 "items"'))
                columns = block.get("columns", [])
                if not isinstance(columns, list) or any(
                    not isinstance(col, dict) or col.get("key") not in ("key", "count", "share_pct")
                    for col in columns
                ):
                    findings.append(_finding(
                        "bad_column", bwhere + ".columns",
                        'terms_distribution 的 items 列只支持 key、count、share_pct，请用对象数组，如 [{"key":"key"},{"key":"count"}]',
                    ))


def validate_profile_plan(plan: Any, profiles_dir: Path | None = None) -> dict[str, Any]:
    """校验「新建方案」的整套设计，返回可执行的修正清单。

    `profiles_dir` 给了才判重名（创建端点自己用 `mkdir` 的 FileExistsError
    转 409，不需要在这儿重复判）。不给就只判名字规则。
    """
    findings: list[dict[str, Any]] = []
    raw: dict[str, Any] = plan if isinstance(plan, dict) else {}
    if not isinstance(plan, dict):
        findings.append(_finding("bad_payload", None, "设计必须是一个对象"))

    if not isinstance(raw.get("name", ""), str):
        findings.append(_finding("bad_payload", "name", "方案名必须是字符串"))
    if raw.get("title") is not None and not isinstance(raw["title"], str):
        findings.append(_finding("bad_payload", "title", "报告标题必须是字符串"))
    if raw.get("group_field") is not None:
        findings.append(_finding("mixed_group", "group_field", "按方案建档时请在指标中指定分组字段"))
    name = str(raw.get("name") or "").strip()
    if not name:
        findings.append(_finding("missing_name", "name", "缺少方案名"))
    elif not PROFILE_NAME_RE.fullmatch(name):
        findings.append(_finding("bad_name", "name", NAME_HINT))
    elif profiles_dir is not None and (Path(profiles_dir) / name).exists():
        findings.append(
            _finding("name_taken", "name", "方案 %s 已经存在 —— 新建不会覆盖它，换一个名字" % name)
        )

    fields = _normalize_fields(raw.get("fields"), findings)
    field_names = [f["name"] for f in fields]
    field_types = {f["name"]: f["type"] for f in fields}

    # 字段池的类型/用途/别名规则**复用导入侧那份**（`selected_fields`），
    # 不在这里另写一套 —— 两套规则迟早会不一致。
    if field_names:
        try:
            from terminator.data.field_pool import selected_fields

            selected_fields(
                {
                    "required_fields": field_names,
                    "field_types": field_types,
                    "field_roles": {f["name"]: f["role"] for f in fields},
                    "field_aliases": {(f.get("alias") or f["name"]): f["name"] for f in fields},
                }
            )
        except ValueError as exc:
            findings.append(_finding("field_pool", "fields", str(exc)))

    metrics = raw.get("metrics")
    if metrics is not None and not isinstance(metrics, list):
        findings.append(_finding("bad_payload", "metrics", "metrics 必须是数组"))
    metric_list = metrics if isinstance(metrics, list) else []
    positions = {m["id"]: i for i, m in enumerate(metric_list) if isinstance(m, dict) and valid_reference(m.get("id"))}
    metric_ids = set(positions)

    # 混着传「复制」和「设计」时，设计会被静默丢掉（创建端点只认 `from`）。
    # 用户以为建的是自己描述的那份，实际拿到的是来源档案的副本。
    source = str(raw.get("from") or "").strip()
    if source and (field_names or metric_list or raw.get("chapters") or raw.get("sections")):
        findings.append(
            _finding(
                "mixed_copy",
                "from",
                "复制已有方案和给一套设计是两条路：给了 from 就不要再给 fields/metrics/chapters/sections",
            )
        )

    if (raw.get("chapters") is not None or raw.get("sections") is not None) and not metric_list:
        findings.append(
            _finding("missing_metrics", "metrics", "给了章节就要同时给 metrics —— 章节里引用的指标得有定义")
        )

    if metric_list:
        report = validate_metric_plan(metric_list, field_names, field_types)
        for item in report["findings"]:
            metric_id = str(item.get("metric") or "")
            hint = item.get("hint") or item.get("kind")
            where = item.get("where") or "metrics"
            if metric_id in positions and not where.startswith("metrics["):
                where = f"metrics[{positions[metric_id]}].{where}"
            findings.append(
                _finding(
                    "metric_%s" % item.get("kind"),
                    where,
                    ("%s：%s" % (metric_id, hint)) if metric_id else str(hint),
                )
            )

    declared = _check_structure(raw, metric_ids, findings)
    if not any(f["kind"] == "bad_payload" for f in findings):
        _check_blocks(raw, declared, metric_ids, findings)
    bodies = raw.get("sections")
    for sid in declared:
        body = bodies.get(sid) if isinstance(bodies, dict) else None
        if not isinstance(body, dict) or not body.get("blocks"):
            findings.append(_finding("empty_blocks", f"sections.{sid}", "请为小节添加内容块"))

    chapters = raw.get("chapters")
    if not chapters:
        findings.append(
            _finding("empty_chapters", "chapters", "章节不能为空 —— 建出来会只有标题，没有任何内容")
        )

    return {
        "ok": not findings,
        "findings": findings,
        "name": name,
        "title": str(raw.get("title") or "").strip() or name,
        "fields": fields,
        "metrics": metric_list,
        "chapters": chapters if isinstance(chapters, list) else [],
        "sections": raw.get("sections") if isinstance(raw.get("sections"), dict) else {},
        "metric_count": len(metric_ids),
        "chapter_count": len(chapters) if isinstance(chapters, list) else 0,
        "section_count": len(declared),
        # #61：渲染器白名单 —— 待审方案的小节 renderer 下拉用，别在前端另抄一份。
        "renderers": sorted(known_renderers()),
    }
