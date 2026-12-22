from __future__ import annotations

import json
import re
from contextlib import nullcontext
from decimal import Decimal, ROUND_HALF_UP
from typing import Any

from terminator.analysis.metrics.standalone.configurable_daily_common import as_bool
from terminator.config.schema import MetricDefinition
from terminator.llm_client import get_llm_client
from terminator.logger import get_logger

logger = get_logger()

_SKIP_KEYS = frozenset({"payload", "id", "buckets", "raw", "debug", "query", "_finding_notice", "_column_placeholders", "terminology_review"})
_TEXT_LIMIT = 80
_NAME_KEYS = ("key", "name", "topic", "label", "theme", "month", "value", "content")
_NAME_KEYS_NESTED = _NAME_KEYS + ("group", "province", "level2", "problem", "catalog", "outer", "type")
_LABELS = {
    "active_grids": "活跃实体数",
    "avg": "均值",
    "avg_hours": "平均处理时长(小时)",
    "average": "月均数量",
    "count": "数量",
    "covered_count": "前 N 个主题合计数量（非标签命中）",
    "covered_share": "覆盖率(%)",
    "doc_count": "数量",
    "exact_reducible": "可减少数量",
    "grid_staff_count": "实体人员数",
    "group_count": "重复组数",
    "month_count": "月数",
    "over_24h": "超时数量",
    "peak": "峰值",
    "per_capita": "人均数量",
    "reduction_pct": "压降比例(%)",
    "satisf_avg": "满意度均值",
    "share_pct": "占比(%)",
    "share_all_pct": "占全部记录(%)",
    "share_hit_pct": "占已识别主题(%)",
    "top3_share_pct": "前三合计占比(%)",
    "matched_pct": "命中主题占比(%)",
    "unmatched_pct": "未命中占比(%)",
    "fallback_rows": "未命中构成",
    "index_total": "全部记录数",
    "hit_total": "已识别主题记录数",
    "label": "名称",
    "agreement_pct": "一致率(%)",
    "disagreement_pct": "不一致率(%)",
    "timely_min_value": "最低及时率(%)",
    "timely_rate": "及时率(%)",
    "solve_rate": "解决率(%)",
    "solve_min_value": "最低解决率(%)",
    "over24_max_value": "最高超时占比(%)",
    "afternoon_pct": "下午记录占比(%)",
    "night_pct": "夜间记录占比(%)",
    "solve_rate_pct": "解决率(%)",
    "timely_rate_pct": "及时率(%)",
    "sample_size": "记录总数",
    "sample_total": "记录总数",
    "total": "合计",
    "valley": "谷值",
}
_LABELS_NESTED = {
    **_LABELS,
    "action": "处置动作",
    "basis": "依据",
    "business_object": "业务对象",
    "by_province": "区域分布",
    "by_second": "二级分类",
    "catalog": "类目",
    "cause_analysis": "原因分析",
    "cause_category": "原因类别",
    "coverage_text": "未覆盖明细",
    "example": "示例",
    "fallback": "未命中",
    "group": "分类",
    "inner": "一级分类",
    "judgement": "合理性判断",
    "latest": "最新月数量",
    "level1": "一级分类",
    "level2": "二级分类",
    "meaning": "含义",
    "mom_pct": "环比(%)",
    "month": "月份",
    "object": "业务对象",
    "order_count": "记录数",
    "outer": "区域",
    "peak_count": "峰值数量",
    "peak_month": "峰值月",
    "problem": "主题",
    "province": "区域",
    "province_count": "涉及区域数",
    "province_detail": "区域分布",
    "provinces": "涉及区域",
    "rank": "排名",
    "reason": "重复原因",
    "reducible": "可减少数量",
    "repeat_pct": "重复率(%)",
    "repeat_times": "重复次数",
    "sample": "示例",
    "theme": "主题",
    "theme_count": "主题数",
    "theme_first": "首位主题",
    "theme_label": "重复类型",
    "theme_labels": "主题标签",
    "top_provinces": "主要区域",
    "trend": "趋势",
    "type": "类型",
    "valley_count": "谷值数量",
    "valley_month": "谷值月",
    "zero_count": "零记录组合数",
    "rows": "明细",
    "items": "明细",
    "group_summary_rows": "一级分类量与趋势明细",
    "level2_count": "分类体系二级分类总数",
    "national_rows": "全国高频问题明细",
    "national_count": "全国高频问题个数",
    "national_total": "前十高频问题合计数量",
    "national_share": "前十高频问题合计占比(%)",
    "province_rows": "分省首位场景明细",
    "province_concentrated": "首位场景占四成以上的区域数",
    "province_repeat_total": "分省重复单数合计",
    "top_province": "记录数首位区域",
    "top_province_theme": "记录数首位区域的首位场景",
    "top_province_share": "记录数首位区域首位场景占比(%)",
    "top_share_province": "首位场景占比最高区域",
    "top_share_theme": "首位场景占比最高场景",
    "top_share_pct": "首位场景占比最高值(%)",
    "low_share_province": "首位场景占比最低区域",
    "low_share_theme": "首位场景占比最低场景",
    "low_share_pct": "首位场景占比最低值(%)",
    "fallback_count": "未命中记录区域数",
    "fallback_provinces": "未命中记录区域",
    "fallback_theme_count": "未命中主题数",
    "total_theme_count": "主题总数",
    "min_repeat": "最小重复次数",
    "zero_rows": "零记录明细",
    "low_count": "月均不足阈值的省侧类目条目数",
    "catalog_count": "涉及类目数",
    "max_catalog": "最多类目数",
    "min_catalog": "最少类目数",
    "average_catalog": "平均类目数",
    "threshold": "阈值",
    "first_count": "首位数量",
    "display_covered_count": "前十五主题合计数量",
    "unmatched_count": "未命中主题数量",
    "label_coverage": "标签覆盖明细",
    "matched_count": "命中主题数量",
    "matched_pct": "命中主题占比(%)",
    "fallback_counts": "未命中数量",
    "missing_count": "主题为空数量",
    "top_coverage": "标签覆盖分布",
}
_DEFAULT_PERCENT_KEYS = (
    "share_pct",
    "mom_pct",
    "reduction_pct",
    "repeat_pct",
    "growth_pct",
    "outer_share_pct",
    "covered_share",
    "national_share",
    "top_province_share",
    "top_share_pct",
    "low_share_pct",
    "share_all_pct",
    "share_hit_pct",
    "top3_share_pct",
    "matched_pct",
    "unmatched_pct",
    "agreement_pct",
    "disagreement_pct",
    "timely_min_value",
    "timely_rate",
    "solve_rate",
    "solve_min_value",
    "over24_max_value",
    "afternoon_pct",
    "night_pct",
)
_DEFAULT_OPTS: dict[str, Any] = {
    "max_depth": 3,
    "top_limit": 0,
    "inner_limit": 0,
    "nested": False,
    "row_keys": (),
    "display_units": {},
    "percent_keys": frozenset(),
}


def _options(definition: MetricDefinition, name: str) -> dict[str, Any]:
    limits = definition.map_param("list_limits")
    top = limits.get(name)
    if top in (None, ""):
        top = definition.int_param("list_limit", default=0)
    return {
        "max_depth": definition.int_param("max_depth", default=3),
        "top_limit": int(top or 0),
        "inner_limit": definition.int_param("inner_limit", default=0),
        "nested": definition.flag("nested_rows"),
        "row_keys": tuple(definition.text_list_param("row_keys")),
        "display_units": dict(definition.map_param("display_units")),
        "display_labels": definition.map_param("display_labels"),
        "percent_keys": frozenset(
            definition.text_list_param("percent_keys") or (_DEFAULT_PERCENT_KEYS if definition.flag("nested_rows") else ())
        ),
    }


def _label(key: str, opts: dict[str, Any]) -> str:
    defaults = _LABELS_NESTED if opts["nested"] else _LABELS
    text = str(opts.get("display_labels", {}).get(key, defaults.get(key, key)))
    if key in opts["percent_keys"]:
        text = text.replace("(%)", "")
    return text


def _display(key: str, value: Any, opts: dict[str, Any]) -> Any:
    if not isinstance(value, (int, float)) or isinstance(value, bool):
        return _num(value)
    if key in opts["percent_keys"]:
        return "%.2f%%" % float(value)
    unit = opts["display_units"].get(key)
    if unit == "分":
        return "%s%s" % ("{:,.2f}".format(float(value)), unit)
    if unit:
        if abs(float(value)) >= 10000:
            return "%.1f万%s" % (float(value) / 10000.0, unit)
        if float(value).is_integer():
            return "%s%s" % ("{:,}".format(int(value)), unit)
        return "%s%s" % ("{:,.1f}".format(float(value)), unit)
    return _num(value)


def _num(value: Any) -> Any:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return value
    if isinstance(value, int) or float(value).is_integer():
        return "{:,}".format(int(value))
    return value


def _flat(value: Any) -> str:
    if isinstance(value, dict):
        return "；".join(
            "%s=%s" % (key, item) for key, item in value.items() if not isinstance(item, (dict, list))
        )
    return str(value)


def _pick_rows(rows: list[Any], depth: int, opts: dict[str, Any]) -> tuple[list[Any], int]:
    total = len(rows)
    limit = opts["top_limit"] if depth <= 1 else opts["inner_limit"]
    if limit and total > limit:
        return rows[:limit], total
    if total <= 10:
        return rows, total
    return rows[:5] + rows[-3:], total


def _row_full(row: dict[str, Any], depth: int, opts: dict[str, Any], parent_count: Any = None) -> str:
    name_key = None
    name = None
    for key in _NAME_KEYS_NESTED:
        candidate = row.get(key)
        if isinstance(candidate, str) and candidate.strip():
            name, name_key = candidate.strip(), key
            break
    list_keys = [key for key, value in row.items() if isinstance(value, (list, tuple))]
    parts: list[str] = []
    if name:
        parts.append(name)
    for key, value in row.items():
        if key == name_key or isinstance(value, (dict, list, tuple)):
            continue
        if value is None or value == "":
            continue
        if any(key.startswith(item + "_") for item in list_keys):
            continue
        parts.append("%s=%s" % (_label(key, opts), _display(key, value, opts)))
    count = row.get("count")
    numeric = isinstance(count, (int, float)) and not isinstance(count, bool)
    if numeric and parent_count:
        parts.append("占上级%.2f%%" % (float(count) / float(parent_count) * 100))
    for key in list_keys:
        parts.append(
            "%s=%s" % (
                _label(key, opts),
                _list_text(row[key], depth + 1, opts, count if numeric else parent_count),
            )
        )
    for key, value in row.items():
        if isinstance(value, dict):
            nested = _compact(value, depth + 1, opts)
            if nested:
                parts.append("%s=%s" % (_label(key, opts), _flat(nested)))
    return "；".join(part for part in parts if part)


def _list_text(items: Any, depth: int, opts: dict[str, Any], parent_count: Any = None) -> str:
    rows = list(items)
    picked, total = _pick_rows(rows, depth, opts)
    parts = []
    for row in picked:
        if not isinstance(row, dict):
            parts.append(str(row))
            continue
        if opts["row_keys"]:
            row = {key: value for key, value in row.items() if key in opts["row_keys"]}
            if not row:
                continue
        if opts["nested"]:
            parts.append(_row_full(row, depth, opts, parent_count))
            continue
        name = None
        for key in _NAME_KEYS:
            candidate = row.get(key)
            if isinstance(candidate, str) and candidate.strip():
                name = candidate.strip()
                break
        count = row.get("count")
        pct = row.get("share_pct")
        if name is None:
            nested = _compact(row, depth + 1, opts)
            if isinstance(nested, dict) and nested:
                flat = ["%s=%s" % (k, v) for k, v in nested.items() if not isinstance(v, (dict, list))]
                if flat:
                    parts.append("；".join(flat))
            continue
        text = name
        if count is not None:
            text += " %s单" % _num(count)
        if row.get("growth_pct") is not None:
            if row.get("previous") is not None:
                text += "，上期%s单" % _num(row["previous"])
            text += "，环比%+.2f%%" % float(row["growth_pct"])
        if pct is not None:
            text += "（%.2f%%）" % float(pct)
        parts.append(text)
    joined = "；".join(part for part in parts if part)
    if total > len(picked):
        joined += "（共%d项）" % total
    return joined


def _compact(value: Any, depth: int = 0, opts: dict[str, Any] | None = None) -> Any:
    opts = opts or _DEFAULT_OPTS
    if depth > opts["max_depth"]:
        return None
    if isinstance(value, dict):
        result: dict[str, Any] = {}
        for key, item in value.items():
            if key in _SKIP_KEYS:
                continue
            if item is None or item == "" or item == [] or item == {}:
                continue
            if isinstance(item, (int, float)) and not isinstance(item, bool):
                result[_label(key, opts)] = _display(key, item, opts)
            else:
                result[_label(key, opts)] = _compact(item, depth + 1, opts)
        return result
    if isinstance(value, (list, tuple)):
        return _list_text(value, depth, opts)
    if isinstance(value, str):
        text = re.sub(r"\s+", " ", value).strip()
        return text[:_TEXT_LIMIT] if len(text) > _TEXT_LIMIT else text
    return _num(value)


def _count_numbers(value: Any) -> int:
    if isinstance(value, dict):
        return sum(_count_numbers(item) for item in value.values())
    if isinstance(value, list):
        return sum(_count_numbers(item) for item in value)
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return 1 if value else 0
    if isinstance(value, str):
        return len(re.findall(r"\d", value)) and len(re.findall(r"\d[\d,\.]*", value)) or 0
    return 0


def _months_text(points: list[Any]) -> str:
    found = set()
    for row in points:
        if not isinstance(row, dict):
            continue
        month = str(row.get("key_as_string") or row.get("period") or row.get("month") or row.get("key") or "")[:7]
        if re.fullmatch(r"[0-9]{4}-(?:0[1-9]|1[0-2])", month):
            found.add(month)
    months = sorted(found)
    if not months:
        return ""
    first, last = months[0], months[-1]
    if first == last:
        return "%s年%d月" % (first[:4], int(first[5:7]))
    if first[:4] == last[:4]:
        return "%s年%d-%d月" % (first[:4], int(first[5:7]), int(last[5:7]))
    return "%s年%d月-%s年%d月" % (first[:4], int(first[5:7]), last[:4], int(last[5:7]))


def choose_fields(value: Any, paths: list[str]) -> Any:
    """Keep the selected object shape; old direct keys still work."""
    if isinstance(value, list):
        return [choose_fields(item, paths) for item in value if isinstance(item, dict)]
    if not isinstance(value, dict):
        return value
    out = {}
    for path in paths:
        if path in value:
            out[path] = value[path]
            continue
        key, dot, rest = path.partition(".")
        if dot and isinstance(value.get(key), dict):
            selected = choose_fields(value[key], [rest])
            if selected:
                existing = out.get(key)
                if not isinstance(existing, dict):
                    out[key] = selected
                elif key not in paths:
                    _merge_fields(existing, selected)
    return out


def _merge_fields(target, source):
    for key, value in source.items():
        if isinstance(value, dict) and isinstance(target.get(key), dict):
            _merge_fields(target[key], value)
        else:
            target[key] = value


def current_period(inputs, context) -> tuple[str, str]:
    period_input = inputs.get("账期")
    points = (period_input.get("points") or []) if isinstance(period_input, dict) else []
    period = _months_text(points)
    if period:
        return period, "upstream"
    window = [context.get("start_date"), context.get("end_date")]
    bounds = _months_text([{"key": point} for point in window if isinstance(point, str)])
    if bounds:
        return bounds, "window"
    month = str((context.get("data_profile") or {}).get("target_month") or "")
    if re.fullmatch(r"[0-9]{6}", month):
        month = month[:4] + "-" + month[4:]
    month_text = _months_text([{"key": month}])
    return month_text, "target" if month_text else "unknown"


def _coverage_fact(value: Any) -> tuple[int, float, float] | None:
    if not isinstance(value, dict) or not isinstance(value.get("label_coverage"), dict):
        return None
    coverage = value["label_coverage"]
    total, hits, pct = coverage.get("sample_size"), coverage.get("matched_count"), coverage.get("matched_pct")
    top = value.get("covered_count")
    if (type(total) is not int or type(hits) is not int or not 0 <= hits <= total or not total
            or type(pct) not in (int, float) or type(top) is not int or not 0 <= top <= hits
            or abs(pct - hits / total * 100) > 0.015):
        return None
    return hits, float(pct), top / total * 100


_QUANTITY = re.compile(r"(?<![0-9.])([+-]?[0-9]+(?:\.[0-9]+)?)([％%]|小时|万)")
_COVERAGE_RATE = re.compile(r"((?:标签|主题)(?:的)?(?:命中率|覆盖率)(?:为|是|约|达|：|:|\s)*)([0-9]+(?:\.[0-9]+)?)([％%])")


def _display_narrative(text: str, digits: int | None, coverage: tuple[float | None, float] | None) -> str:
    if coverage:
        actual, top = coverage

        def guard(match):
            # Only correct an explicit, mistakenly named TOP N percentage, not a
            # historical comparison, a denominator selection, or arbitrary LLM prose.
            prefix = re.split(r"[。；;!?！？\n]", match.string[:match.start()])[-1]
            tail = match.string[match.end():].lstrip()
            current = float(match[2])
            if (re.fullmatch(r"\s*(?:[-•]\s*)?(?:本期|当期|本次)(?:整体|总体|全量)?(?:的)?\s*", prefix)
                    and (not tail or tail[0] in "。；;!?！？、，,")
                    and abs(current - top) <= 0.02
                    and (actual is None or abs(actual - top) > 0.03 and abs(current - actual) > 0.02)):
                if actual is None:
                    return f"前 N 个主题合计占比为{match[2]}{match[3]}"
                precision = 2 if digits is None else digits
                return f"{match[1]}{actual:.{precision}f}{match[3]}"
            return match[0]
        text = _COVERAGE_RATE.sub(guard, text)
    if digits is None:
        return text
    exponent = Decimal(1).scaleb(-digits)
    def quantity(match):
        if len(match[1]) > 20:
            return match[0]
        return f"{Decimal(match[1]).quantize(exponent, rounding=ROUND_HALF_UP):.{digits}f}{match[2]}"
    return _QUANTITY.sub(quantity, text)


class Module:
    module = "chapter_summary"

    REQUIRES_LLM = True

    PARAM_KEYS = (
        "display_labels",
        "content_field",
        "tag_fields",
        "chapter_id",
        "max_chars",
        "min_numbers",
        "narrative_digits",
        "prompt",
        "max_depth",
        "list_limit",
        "list_limits",
        "inner_limit",
        "nested_rows",
        "row_keys",
        "pick",
        "display_units",
        "percent_keys",
        "verify_terms",
        "terminology_policy",
        "terminology_max_terms",
        "terminology_max_raw",
    )

    def build_query(self, definition: MetricDefinition, context: dict[str, Any]) -> dict[str, Any] | None:
        return None

    def collect_facts(self, definition: MetricDefinition, inputs: dict[str, Any], context: dict[str, Any]):
        """The exact facts used by model runs, shared with the model-free scope check."""
        pick = definition.map_param("pick")
        payload: dict[str, Any] = {}
        coverage_facts = {}
        coverage_sources = 0
        guard_facts: set[tuple[float | None, float]] = set()
        for name in definition.inputs:
            value = inputs.get(name)
            if value is None:
                continue
            raw_keys = pick.get(name)
            keys = raw_keys if isinstance(raw_keys, list) else []
            if isinstance(value, dict) and isinstance(value.get("label_coverage"), dict):
                coverage_sources += 1
            coverage = _coverage_fact(value)
            if coverage is not None:
                hits, actual, top = coverage
                full = not keys or "label_coverage" in keys
                top_chosen = not keys or any(key in {"covered_count", "display_covered_count", "top_coverage"} for key in keys)
                picked_facts = {}
                if full or "label_coverage.matched_count" in keys:
                    picked_facts["真实标签命中数量"] = hits
                if full or "label_coverage.matched_pct" in keys:
                    picked_facts["真实标签命中率"] = f"{actual:.2f}%"
                if top_chosen:
                    if "top_coverage" in keys or not keys:
                        picked_facts["前 N 个主题合计占比（不是标签命中率）"] = f"{top:.2f}%"
                    guard_facts.add((actual if "真实标签命中率" in picked_facts else None, top))
                if picked_facts:
                    coverage_facts[name] = picked_facts
            if isinstance(keys, list) and keys:
                value = choose_fields(value, keys)
            compacted = _compact(value, 0, _options(definition, name))
            if compacted:
                payload[name] = compacted
        numbers = _count_numbers(payload)
        period, period_kind = current_period(inputs, context)
        if period:
            period_label = "方案目标月份（不代表所有上游的数据范围）" if period_kind == "target" else "实际统计账期"
            payload = {period_label: period, **payload}
        if coverage_facts:
            payload["已选的标签覆盖口径（来自同一上游）"] = coverage_facts
        return payload, numbers, period, period_kind, coverage_facts, coverage_sources, guard_facts

    def normalize(self, definition: MetricDefinition, response: dict[str, Any], context: dict[str, Any]) -> dict[str, Any]:
        inputs = context.get("metric_inputs") or {}
        payload, numbers, period, period_kind, coverage_facts, coverage_sources, guard_facts = (
            self.collect_facts(definition, inputs, context)
        )
        minimum = definition.int_param("min_numbers", default=6)
        result = {
            "id": definition.id,
            "chapter_id": definition.text_param("chapter_id", default=""),
            "numbers": numbers,
            "text": "",
            "payload": payload,
        }
        if numbers < minimum:
            logger.warning("chapter summary skipped: %s has only %d numbers", definition.id, numbers)
            result["_finding_status"] = "insufficient_data"
            result["_finding_notice"] = "本节可用数据不足，未生成核心发现。"
            return result
        prompt = str(definition.params.get("prompt") or "").strip()
        if not prompt:
            result["_finding_status"] = "prompt_missing"
            result["_finding_notice"] = "本节未配置分析提示词，未生成核心发现。"
            return result
        raw_digits = definition.params.get("narrative_digits")
        digits = raw_digits if type(raw_digits) is int and 0 <= raw_digits <= 6 else None
        if period_kind == "target":
            prompt += "\n方案目标月份只说明出报告的月份，不能代替上游累计期。没有源数据证明的起止时间，不要假定。"
        elif period:
            prompt += "\n本次只按事实中的实际统计账期撰写；不要使用提示词旧例中的年月或固定月数。"
        if coverage_facts or guard_facts:
            prompt += "\n只有已选的真实标签命中率可作标签覆盖率；没有选中则不写。前 N 合计不是覆盖率。"
        if digits is not None:
            prompt += f"\n百分比、时长（小时）及万单位写为 {digits} 位小数；整数工单数和年月按原样。"
        text = self._llm(prompt, payload, definition.int_param("max_chars", default=220))
        if not text:
            if text is not None:
                result["_finding_status"] = "model_empty"
            else:
                result["_finding_status"] = "model_unavailable" if get_llm_client().is_available else "model_missing"
            result["_finding_notice"] = (
                "本期模型服务不可用，核心发现暂缺。"
                if text is None
                else "模型未返回有效内容，核心发现暂缺。"
            )
            return result
        terminology = {}
        if as_bool(definition.params.get("verify_terms")):
            text = self._verified(text, context, definition, audit=terminology)
            if terminology:
                result["terminology_review"] = terminology["audit"]
        guard = next(iter(guard_facts)) if coverage_sources == 1 and len(guard_facts) == 1 else None
        result["_finding_status"] = "complete"
        result["text"] = _display_narrative(text, digits, guard)
        if terminology:
            from terminator.report_terminology import record

            record(definition.id, definition.text_param("chapter_id"), result["text"], terminology)
        return result

    def _verified(self, text: str, context: dict[str, Any], definition: MetricDefinition, *, audit=None) -> str:
        if not text:
            return text

        def unverified(reason: str, body: str = text) -> str:
            logger.warning(
                "本节术语校验未完成：指标 %s，章节 %s，%s",
                definition.id, definition.text_param("chapter_id") or "未指定", reason,
            )
            return body + "（本节术语校验未完成）"

        index = str(context.get("es_index") or "").strip()
        scoped = bool(context.get("profile_path") or context.get("data_profile"))
        try:
            from terminator.analysis.metrics.standalone import terminology_check as checker
        except ImportError:
            return unverified("术语校验组件不可用")
        if not scoped and not index:
            return unverified("未提供索引")
        known = []
        try:
            from terminator.data.es_client import create_es_client

            known = checker._known(context)

            if scoped:
                from terminator.analysis.terminology_scope import allowed_fields, bind_scope, current_counter
                from terminator.report_terminology import active, public_counts

                terms = checker.extract_candidates(text, known)
                data = context.get("data_profile") or {}
                scope = bind_scope(context, definition)
                field, tags = allowed_fields(definition, data, checker.DEFAULT_TAG_FIELDS)
                cap, raw = checker.policy(definition.params, data)
                opts = dict(known=known, field=field, tag_fields=tags, max_terms=cap, max_raw=raw, retain_states=True)
                if terms:
                    shared = context.get("es")
                    # Local/unauthorized/unknown sources cannot emit a false negative.
                    if shared is None:
                        raise ValueError("没有可核实的术语查询权限")
                    with current_counter(shared, scope, prove=active()) as (counter, version):
                        outcome = checker.check_terminology(text, counter, scope.index, **opts)
                else:
                    version = None
                    outcome = checker.check_terminology(text, None, scope.index, **opts)
                if audit is not None:
                    audit.update(audit=public_counts(outcome), states=outcome["_term_states"], source=version,
                                 scope=scope.stamp, start=context.get("start_date"), end=context.get("end_date"))
            else:
                # Retain the direct legacy module-call interface; report paths always supply scope.
                shared = context.get("es")
                with (nullcontext(shared) if shared is not None else create_es_client()) as es:
                    outcome = checker.check_terminology(
                        text, es, index, known=known,
                        field=definition.text_param("content_field", default="content"),
                        tag_fields=definition.text_list_param("tag_fields") or checker.DEFAULT_TAG_FIELDS,
                    )
        except Exception as exc:
            if scoped and audit is not None:
                from terminator.report_terminology import display_notice, public_counts

                # A failure before any observation is not a candidate cap, true zero or hit.
                states = dict.fromkeys(checker.extract_candidates(text, known), "error")
                audit["audit"] = public_counts(checker.counts(states), available=False)
                return unverified("校验调用失败（%s）" % type(exc).__name__, text + display_notice(audit["audit"]))
            return unverified("校验调用失败（%s）" % type(exc).__name__)
        if not isinstance(outcome, dict) or outcome.get("ok") is False or outcome.get("error"):
            return unverified("校验未返回有效结果")
        checked = outcome.get("text")
        if not isinstance(checked, str) or not checked.strip():
            return unverified("校验未返回正文")
        errors = outcome.get("query_errors", 0)
        skipped = outcome.get("skipped_terms", 0)
        truncated = outcome.get("truncated_terms", 0)
        if scoped:
            from terminator.report_terminology import display_notice

            checked += display_notice(outcome)
        if errors or skipped or truncated:
            return unverified(f"候选截断 {truncated} 项，查询异常 {errors} 项，原文预算跳过 {skipped} 项", checked)
        return checked

    def _llm(self, template: str, payload: dict[str, Any], max_chars: int) -> str | None:
        llm = get_llm_client()
        if not llm.is_available:
            return None
        evidence = json.dumps(payload, ensure_ascii=False, default=str)
        prompt = template.replace("{payload}", evidence)
        if "{payload}" not in template:
            prompt += "\n本次数据：" + evidence
        prompt = prompt.replace("{max_chars}", str(max_chars))
        for attempt in range(2):
            try:
                return self._limit(llm.chat(prompt).strip(), max_chars)
            except Exception as exc:
                logger.warning("chapter summary LLM failed (attempt %d): %s", attempt + 1, type(exc).__name__)
        return None

    def _limit(self, text: str, max_chars: int) -> str:
        text = re.sub(r"^\s*[#*\->]+\s*", "", str(text or ""))
        text = text.replace("**", "").replace("｜", "|")
        text = re.sub(r"\n+\s*[-—•·]?\s*", "", text)
        text = re.sub(r"\s+", " ", text).strip()
        text = re.sub(r"[，、；：,;:]+\s*。", "。", text)
        text = re.sub(r"。{2,}", "。", text)
        if len(text) <= max_chars:
            return text
        kept = ""
        for segment in re.findall(r"[^。！？!?；;]+[。！？!?；;]*", text):
            if len(kept) + len(segment) > max_chars:
                break
            kept += segment
        kept = kept.strip().rstrip("，、；：,;:")
        if kept:
            return kept if kept.endswith(("。", "！", "？")) else kept + "。"
        head = text[:max_chars]
        pos = max(head.rfind("，"), head.rfind(","))
        return (head[:pos] if pos >= max_chars * 0.6 else head).rstrip("，、；：,;:") + "。"
