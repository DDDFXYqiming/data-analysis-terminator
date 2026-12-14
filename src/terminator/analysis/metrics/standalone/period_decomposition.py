"""两期总量变化的分组分解。

## 它在回答什么问题

月报里写「订单净增 10 单」，读者一定会问：哪几个渠道拉动的？有没有渠道在
往下掉、只是被涨的那几个遮住了？

把两期榜单并排看是答不了这个问题的 —— 榜单按各自期的规模排序，两边的
行对不齐；更麻烦的是**归零组**：上期有、本期归零的渠道不会出现在本期榜单
里，而它恰恰是往下拉最狠的那个。

所以这里做的是「按两期键的并集逐组算差额」，而不是「比两个榜单」。

## 输入

两个来源任选：

1. **上游结果**（`context["metric_inputs"]`）：某期分组计数模块的 `rows`/`items`，
   每行至少要有分组名和计数。
2. **ES 聚合**：给时间字段 + 两个区间 + 单值分组字段，自己拉两期计数。

首版只处理**可加的记录数**。比例、均值、分位数不能这样相减 —— 两期分母不同，
差出来的数没有意义。

## 输出

- `rows`：两期键并集，每组 `{group, before, after, delta, state}`
  - `state` = `added`（上期为零）/ `removed`（本期为零）/ `kept`（两期都有）
- `before_total` / `after_total` / `delta_total`
- `increase`（正向合计）/ `decrease`（负向合计，取正数表示「减少了多少」）
- `row_limit_applied` / `rows_omitted`：限行时明确说明还有多少组没列出来，
  不能让读者以为表里的就是全部

## 几个必须守住的边界

- **截断桶不能当零**：上游桶带 `doc_count_error_upper_bound` 或最后一项是
  「其他」聚合时，那一组不是「真的这么少」，标 `truncated` 而不是算进差额。
- **净变化为零仍要给两边**：甲 +25、乙 −25 时 `delta_total` 是 0，但正文要能
  说「三个渠道涨、两个渠道跌，正好抵消」。所以正向/负向合计独立给。
- **缺失分组值单列**：键为 `None` 或空串的组归到 `(未填)`，并单独计数，不能
  悄悄并进别的组。
- 只做数值分解，**不推断因果**。「甲渠道 +25」不等于「甲渠道带来了增长」。
"""

from __future__ import annotations

from typing import Any

from terminator.config.schema import MetricDefinition

#: 没有分组值的行归到这个键。**单列而不是丢弃** —— 丢掉会让两期合计对不上，
#: 而对不上正是这个模块最需要保住的性质。
MISSING_GROUP = "(未填)"

#: 上游分桶可能因为 `size` 截断。这些标记说明「最后一项不是全量」。
_TRUNCATION_FLAGS = ("doc_count_error_upper_bound", "sum_other_doc_count")


def _number(value: Any) -> float | None:
    """把一个可能是字符串/None/布尔的值转成数字。转换不了就是 None。

    布尔要单独挡掉：`isinstance(True, int)` 在 Python 里成立，不挡的话
    某个 `flag: true` 会被当成 1 加进总量。
    """
    if value is None or isinstance(value, bool):
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _clean_number(value: float) -> int | float:
    """整数就用 int 输出，别写成 `10.0` —— 计数没有小数位。"""
    if value == int(value):
        return int(value)
    return round(value, 6)


def _group_of(row: dict[str, Any], group_key: str) -> str:
    raw = row.get(group_key)
    if raw is None:
        raw = row.get("key")
    if raw is None:
        return MISSING_GROUP
    text = str(raw).strip()
    return text or MISSING_GROUP


def _count_of(row: dict[str, Any], count_key: str) -> float | None:
    value = _number(row.get(count_key))
    if value is not None:
        return value
    # 上游常见写法：`doc_count`、`count`、`total`。按顺序兜底，
    # 但**不猜** `value` —— 那在不同模块里含义不一样。
    for key in ("doc_count", "count", "total"):
        if key == count_key:
            continue
        value = _number(row.get(key))
        if value is not None:
            return value
    return None


def _is_truncated(payload: Any) -> bool:
    """上游这一桶是不是被截断过。"""
    if not isinstance(payload, dict):
        return False
    for flag in _TRUNCATION_FLAGS:
        value = _number(payload.get(flag))
        if value:
            return True
    return False


def _rows_of(payload: Any) -> list[dict[str, Any]]:
    """从上游结果里取行。`rows` 优先，其次 `items`。

    两者都存在时取 `rows`：那是有序、已经算过派生字段的那一份。
    """
    if isinstance(payload, list):
        return [row for row in payload if isinstance(row, dict)]
    if not isinstance(payload, dict):
        return []
    for key in ("rows", "items", "buckets"):
        value = payload.get(key)
        if isinstance(value, list):
            return [row for row in value if isinstance(row, dict)]
    return []


def _upstream(payload: Any) -> Any:
    """把上游结果剥到「能取出行」的那一层。

    见得到的三种形状：

    1. `{id, rows: [...]}` / `{items: [...]}` —— 直接就是行
    2. `{aggregations: {by_group: {buckets: [...]}}}` —— 自己 `build_query`
       拉回来的 ES 响应，桶在 `by_group` 下面
    3. `[...]` —— 裸数组

    第 2 种要往下钻两层。不钻的话 `_rows_of` 拿到 `{"by_group": {...}}`，
    里面既没有 `rows` 也没有 `items`，最后报「计数读不出来」—— 错误地点
    离真正的问题（形状没剥到位）隔了两层。
    """
    if not isinstance(payload, dict):
        return payload
    if "rows" in payload or "items" in payload:
        return payload
    for key in ("aggregations", "data", "result"):
        inner = payload.get(key)
        if isinstance(inner, dict):
            return _upstream(inner)
        if isinstance(inner, list):
            return inner
    # ES 聚合层：`{by_group: {buckets: [...]}}`
    for value in payload.values():
        if isinstance(value, dict) and "buckets" in value:
            return _upstream(value)
    return payload


def _period_counts(
    payload: Any, group_key: str, count_key: str
) -> dict[str, float] | None:
    """把一期结果整理成 `{组名: 计数}`。有任何一行取不到计数就返回 None。

    返回 None 而不是「跳过那一行」：跳过会让这一期的合计变小，而合计变小
    在下游会表现成「这期少了」，读者根本看不出是数据问题。
    """
    rows = _rows_of(_upstream(payload))
    if not rows:
        return None
    counts: dict[str, float] = {}
    for row in rows:
        value = _count_of(row, count_key)
        if value is None:
            return None
        group = _group_of(row, group_key)
        counts[group] = counts.get(group, 0.0) + value
    return counts


def _pick(direct: Any, inputs: dict[str, Any], metric_key: Any, default_key: str = "") -> Any:
    """按优先级取一期数据：配置里直接给的 > 上游按指标名取的 > 上游的
    `before`/`after` 约定键。

    写成函数而不是一串 `or`：`or` 链里空列表 `[]` 是假值，会被静默跳过，
    于是「上游明明给了一个空结果」被当成「没给」，最后报的错误是关于另一
    件事的 —— 排查时会往完全错的方向找。
    """
    if direct is not None:
        return direct
    if metric_key:
        key = str(metric_key)
        if key in inputs:
            return inputs[key]
    if default_key and default_key in inputs:
        return inputs[default_key]
    return None


def _es_period_query(
    field: str, start: str, end: str, group_field: str, size: int
) -> dict[str, Any]:
    return {
        "size": 0,
        "query": {
            "bool": {
                "filter": [
                    {"range": {field: {"gte": start, "lt": end}}},
                ]
            }
        },
        "aggs": {
            "by_group": {
                "terms": {"field": group_field, "size": size},
            }
        },
    }


class Module:
    module = "period_decomposition"

    PARAM_KEYS = (
        "before",
        "after",
        "group_key",
        "count_key",
        "group_field",
        "time_field",
        "before_start",
        "before_end",
        "after_start",
        "after_end",
        "top_n",
        "before_metric",
        "after_metric",
    )

    def build_query(self, definition: MetricDefinition, context: dict[str, Any]) -> Any:
        """只在没有上游结果时才自己查 ES。"""
        params = definition.params or {}
        inputs = context.get("metric_inputs") or {}
        if params.get("before_metric") or params.get("after_metric") or inputs:
            return None
        field = params.get("time_field")
        group_field = params.get("group_field")
        if not field or not group_field:
            return None
        return {
            "before": _es_period_query(
                str(field),
                str(params.get("before_start") or ""),
                str(params.get("before_end") or ""),
                str(group_field),
                int(params.get("top_n") or 50),
            ),
            "after": _es_period_query(
                str(field),
                str(params.get("after_start") or ""),
                str(params.get("after_end") or ""),
                str(group_field),
                int(params.get("top_n") or 50),
            ),
        }

    def normalize(
        self, definition: MetricDefinition, response: dict[str, Any], context: dict[str, Any]
    ) -> dict[str, Any]:
        params = definition.params or {}
        group_key = str(params.get("group_key") or "group")
        count_key = str(params.get("count_key") or "count")
        top_n = int(params.get("top_n") or 0)

        inputs = context.get("metric_inputs") or {}
        before_payload = _pick(
            params.get("before"), inputs, params.get("before_metric"), "before"
        )
        after_payload = _pick(
            params.get("after"), inputs, params.get("after_metric"), "after"
        )

        # 没给上游时，用 build_query 拉回来的两份聚合
        if before_payload is None and isinstance(response, dict):
            before_payload = response.get("before")
        if after_payload is None and isinstance(response, dict):
            after_payload = response.get("after")

        before_truncated = _is_truncated(
            _upstream(before_payload) if isinstance(before_payload, dict) else None
        )
        after_truncated = _is_truncated(
            _upstream(after_payload) if isinstance(after_payload, dict) else None
        )

        before = _period_counts(before_payload, group_key, count_key)
        after = _period_counts(after_payload, group_key, count_key)

        errors: list[str] = []
        if before is None:
            errors.append("上期分组计数读不出来（缺分组名或计数）")
        if after is None:
            errors.append("本期分组计数读不出来（缺分组名或计数）")
        if errors:
            return {
                "rows": [],
                "before_total": None,
                "after_total": None,
                "delta_total": None,
                "increase": None,
                "decrease": None,
                "truncated": before_truncated or after_truncated,
                "errors": errors,
            }

        groups = list(before.keys())
        for group in after:
            if group not in before:
                groups.append(group)

        all_deltas = {group: after.get(group, 0.0) - before.get(group, 0.0) for group in groups}

        rows: list[dict[str, Any]] = []
        for group in groups:
            before_value = before.get(group, 0.0)
            after_value = after.get(group, 0.0)
            if group not in after:
                state = "removed"
            elif group not in before:
                state = "added"
            else:
                state = "kept"
            rows.append(
                {
                    "group": group,
                    "before": _clean_number(before_value),
                    "after": _clean_number(after_value),
                    "delta": _clean_number(all_deltas[group]),
                    "state": state,
                }
            )

        # 差额大的排前面；同额按本期的量排。读者想看的是「谁在动」。
        rows.sort(
            key=lambda row: (-abs(float(row["delta"])), -float(row["after"]), str(row["group"]))
        )

        omitted = 0
        if top_n > 0 and len(rows) > top_n:
            omitted = len(rows) - top_n
            rows = rows[:top_n]

        before_total = sum(before.values())
        after_total = sum(after.values())
        # 合计**按全量算**，不受 top_n 影响：限行只影响展示。
        # 否则「净变化」会随着 top_n 变，那不是报告，那是抽样。
        increase = sum(delta for delta in all_deltas.values() if delta > 0)
        decrease = sum(-delta for delta in all_deltas.values() if delta < 0)

        return {
            "rows": rows,
            "before_total": _clean_number(before_total),
            "after_total": _clean_number(after_total),
            "delta_total": _clean_number(after_total - before_total),
            "increase": _clean_number(increase),
            "decrease": _clean_number(decrease),
            "group_count": len(groups),
            "rows_omitted": omitted,
            "truncated": before_truncated or after_truncated,
            "missing_group_rows": sum(1 for row in rows if row["group"] == MISSING_GROUP),
        }
