from __future__ import annotations

import json
import re
from contextlib import nullcontext
from typing import Any

from terminator.analysis.metrics.standalone.configurable_daily_common import as_bool
from terminator.config.schema import MetricDefinition
from terminator.llm_client import get_llm_client
from terminator.logger import get_logger

logger = get_logger()

_SKIP_KEYS = frozenset({"payload", "id", "buckets", "raw", "debug", "query", "_finding_notice", "_column_placeholders"})
_TEXT_LIMIT = 80
_NAME_KEYS = ("key", "name", "topic", "label", "theme", "month", "value", "content")
_NAME_KEYS_NESTED = _NAME_KEYS + ("group", "province", "level2", "problem", "catalog", "outer", "type")
_LABELS = {
    "active_grids": "活跃实体数",
    "avg": "均值",
    "avg_hours": "平均处理时长(小时)",
    "average": "月均数量",
    "count": "数量",
    "covered_count": "覆盖数量",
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
        # 增幅榜的本期数量可能相同，不能把它压成普通的名称和数量。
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
        month = str(row.get("key") or "")[:7]
        if len(month) == 7 and month[4] == "-":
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
    )

    def build_query(self, definition: MetricDefinition, context: dict[str, Any]) -> dict[str, Any] | None:
        return None

    def normalize(self, definition: MetricDefinition, response: dict[str, Any], context: dict[str, Any]) -> dict[str, Any]:
        inputs = context.get("metric_inputs") or {}
        pick = definition.map_param("pick")
        payload: dict[str, Any] = {}
        for name in definition.inputs:
            value = inputs.get(name)
            if value is None:
                continue
            keys = pick.get(name)
            if keys:
                if isinstance(value, dict):
                    value = {key: value[key] for key in keys if key in value}
                elif isinstance(value, list):
                    value = [
                        {key: item for key, item in row.items() if key in keys} if isinstance(row, dict) else row
                        for row in value
                    ]
            compacted = _compact(value, 0, _options(definition, name))
            if compacted:
                payload[name] = compacted
        period = _months_text((inputs.get("账期") or {}).get("points") or [])
        if period:
            payload = {"账期": period, **payload}
        numbers = _count_numbers(payload)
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
            result["_finding_notice"] = "本节可用数据不足，未生成核心发现。"
            return result
        prompt = str(definition.params.get("prompt") or "").strip()
        if not prompt:
            result["_finding_notice"] = "本节未配置分析提示词，未生成核心发现。"
            return result
        text = self._llm(prompt, payload, definition.int_param("max_chars", default=220))
        if not text:
            result["_finding_notice"] = (
                "本期模型服务不可用，核心发现暂缺。"
                if text is None
                else "模型未返回有效内容，核心发现暂缺。"
            )
            return result
        if as_bool(definition.params.get("verify_terms")):
            text = self._verified(text, context, definition)
        result["text"] = text
        return result

    def _verified(self, text: str, context: dict[str, Any], definition: MetricDefinition) -> str:
        if not text:
            return text

        def unverified(reason: str, body: str = text) -> str:
            # 不把模型原文、ES 地址或异常消息写进报告/日志。
            logger.warning(
                "本节术语校验未完成：指标 %s，章节 %s，%s",
                definition.id, definition.text_param("chapter_id") or "未指定", reason,
            )
            return body + "（本节术语校验未完成）"

        index = str(context.get("es_index") or "").strip()
        if not index:
            return unverified("未提供索引")
        try:
            from terminator.analysis.metrics.standalone import terminology_check as checker
        except ImportError:
            return unverified("术语校验组件不可用")
        try:
            from terminator.data.es_client import create_es_client

            shared = context.get("es")
            with (nullcontext(shared) if shared is not None else create_es_client()) as es:
                outcome = checker.check_terminology(
                    text, es, index, known=checker._known(context),
                    field=definition.text_param("content_field", default="content"),
                    tag_fields=definition.text_list_param("tag_fields") or checker.DEFAULT_TAG_FIELDS,
                )
        except Exception as exc:
            return unverified("校验调用失败（%s）" % type(exc).__name__)
        if not isinstance(outcome, dict) or outcome.get("ok") is False or outcome.get("error"):
            return unverified("校验未返回有效结果")
        checked = outcome.get("text")
        if not isinstance(checked, str) or not checked.strip():
            return unverified("校验未返回正文")
        errors = outcome.get("query_errors", 0)
        skipped = outcome.get("skipped_terms", 0)
        if errors or skipped:
            return unverified(f"查询异常 {errors} 项，原文查询限额跳过 {skipped} 项", checked)
        return checked

    def _llm(self, template: str, payload: dict[str, Any], max_chars: int) -> str | None:
        llm = get_llm_client()
        if not llm.is_available:
            return None
        prompt = template.replace("{payload}", json.dumps(payload, ensure_ascii=False, default=str))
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
