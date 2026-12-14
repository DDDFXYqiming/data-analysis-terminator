"""直接标准化率。

## 它在回答什么问题

「两家门店接到的简单单和复杂单比例相反。若按同样的订单结构比较，
哪家按时完成率更高？」

粗率（合计成功 ÷ 合计分母）会受**各自结构**影响：一家恰好接到的都是简单单，
它的粗率天然好看。这不是它做得更好，是它的单更好做。直接标准化用一套
**共同权重**（参考结构）把各层率重新加权，把结构差异剥掉。

例如，采用同一套权重比较两组数据。

| | 简单单 | 复杂单 | 粗率 | 标准化率（各 50%） |
|---|---|---|---|---|
| 甲 | 81/90 = 90% | 5/10 = 50% | 86/100 = 86% | (90+50)/2 = **70%** |
| 乙 | 10/10 = 100% | 54/90 = 60% | 64/100 = 64% | (100+60)/2 = **80%** |

粗率甲 > 乙，标准化后**排序反转**。所以两个率必须并列给出来，
只报一个会让读者得出相反结论。

## 输入

上游给**分层明细**：每行 `{group, stratum, successes, denominator}`，
外加一套共同权重 `weights: {stratum: weight}`。

不是「每组的合计率」—— 那样结构信息已经丢了，标准化无从谈起。

## 必须守住的边界

- **权重非负且合计为 1**。合计不是 1（容差 1e-6）就拒绝计算，不偷偷归一化：
  归一化会掩盖「上游权重表写漏了一层」这种错。
- **成功数不能超过分母**。超过说明上游把两个字段搞反了，报出来不硬算。
- **正权重层缺失就不可比**。某组缺了一个权重 > 0 的层，它的标准化率就
  不是同一个参考结构下的结果 —— 明确报 `incomparable`，**不补零、不重分权重**。
- **分母为零的层不可比**，同理。补零等于宣布「这层一次没发生」，那是编数据。
- 只作结构调整，**不推断因果**。「按同一结构比较后更高」不是「因为它更好」。
"""

from __future__ import annotations

from typing import Any

from terminator.config.schema import MetricDefinition

#: 权重合计的容差。浮点累加会有尾差，1e-6 足够严也足够宽容。
WEIGHT_TOLERANCE = 1e-6


def _number(value: Any) -> float | None:
    """转数字；转不了返回 None。布尔单独挡（`isinstance(True, int)` 为真）。"""
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value)
    if isinstance(value, str):
        text = value.strip().replace(",", "")
        if not text:
            return None
        try:
            return float(text)
        except ValueError:
            return None
    return None


def _rows_of(payload: Any) -> list[dict[str, Any]]:
    """从上游取行。裸数组 / `{rows:[...]}` / `{items:[...]}` 都吃。"""
    if isinstance(payload, list):
        return [row for row in payload if isinstance(row, dict)]
    if not isinstance(payload, dict):
        return []
    for key in ("rows", "items", "data"):
        value = payload.get(key)
        if isinstance(value, list):
            return [row for row in value if isinstance(row, dict)]
        if isinstance(value, dict):
            nested = _rows_of(value)
            if nested:
                return nested
    return []


def _stratum_key(row: dict[str, Any], stratum_field: str) -> str:
    value = row.get(stratum_field)
    text = str(value).strip() if value is not None else ""
    return text or "(未填)"


def _group_key(row: dict[str, Any], group_field: str) -> str:
    value = row.get(group_field)
    text = str(value).strip() if value is not None else ""
    return text or "(未填)"


def _normalize_weights(raw: Any) -> tuple[dict[str, float], str | None]:
    """把权重表整理成 `{层: 权重}`，顺带校验。

    返回 `(weights, error)`。error 非空时调用方必须拒绝计算 ——
    权重表有问题时算出来的标准化率**看着完全正常**，这是最危险的一种错。
    """
    if not isinstance(raw, dict) or not raw:
        return {}, "没有提供共同权重表（weights），无法做直接标准化"
    weights: dict[str, float] = {}
    for key, value in raw.items():
        name = str(key).strip()
        number = _number(value)
        if number is None:
            return {}, f"权重「{name}」不是数字"
        if number < 0:
            return {}, f"权重「{name}」为负（{number}），权重必须非负"
        weights[name or "(未填)"] = number
    total = sum(weights.values())
    if abs(total - 1.0) > WEIGHT_TOLERANCE:
        return {}, f"权重合计为 {round(total, 6)}，必须等于 1"
    return weights, None


def _standardize(
    rows: list[dict[str, Any]],
    group_field: str,
    stratum_field: str,
    success_field: str,
    denominator_field: str,
    weights: dict[str, float],
) -> dict[str, Any]:
    # group -> stratum -> [successes, denominator]
    buckets: dict[str, dict[str, list[float]]] = {}
    duplicate_keys: list[str] = []
    invalid_counts: list[str] = []
    over_denominator: list[str] = []
    seen: set[tuple[str, str]] = set()

    for row in rows:
        group = _group_key(row, group_field)
        stratum = _stratum_key(row, stratum_field)
        key = (group, stratum)
        if key in seen:
            duplicate_keys.append(f"{group}/{stratum}")
            continue
        seen.add(key)

        successes = _number(row.get(success_field))
        denominator = _number(row.get(denominator_field))
        if successes is None or denominator is None:
            invalid_counts.append(f"{group}/{stratum}")
            continue
        if successes < 0 or denominator < 0:
            invalid_counts.append(f"{group}/{stratum}")
            continue
        if successes > denominator:
            over_denominator.append(f"{group}/{stratum}")
            continue
        buckets.setdefault(group, {})[stratum] = [successes, denominator]

    group_rows: list[dict[str, Any]] = []
    stratum_rows: list[dict[str, Any]] = []

    for group in sorted(buckets):
        layers = buckets[group]
        sum_success = sum(v[0] for v in layers.values())
        sum_denom = sum(v[1] for v in layers.values())

        missing: list[str] = []
        zero_denom: list[str] = []
        contributions: list[tuple[str, float, float]] = []  # (层, 层内率, 加权贡献)

        for stratum, weight in sorted(weights.items()):
            if weight <= 0:
                # 权重为 0 的层不参与加权，缺了也不影响可比性
                continue
            cell = layers.get(stratum)
            if cell is None:
                missing.append(stratum)
                continue
            successes, denominator = cell
            if denominator <= 0:
                zero_denom.append(stratum)
                continue
            rate = successes / denominator
            contributions.append((stratum, rate, rate * weight))
            stratum_rows.append(
                {
                    "group": group,
                    "stratum": stratum,
                    "successes": successes,
                    "denominator": denominator,
                    "rate": round(rate, 6),
                    "weight": round(weight, 6),
                    "contribution": round(rate * weight, 6),
                }
            )

        item: dict[str, Any] = {
            "group": group,
            "successes": sum_success,
            "denominator": sum_denom,
            "crude_rate": round(sum_success / sum_denom, 6) if sum_denom else None,
            "standardized_rate": None,
            "status": "ok",
        }
        if missing or zero_denom:
            # 不可比：不补零、不重分权重 —— 那会让这个组的标准化率变成
            # 「另一种参考结构下的结果」，和别的组并列就是错的
            item["status"] = "incomparable"
            reasons = []
            if missing:
                reasons.append(f"缺少正权重层：{'、'.join(missing)}")
            if zero_denom:
                reasons.append(f"分母为零的层：{'、'.join(zero_denom)}")
            item["reason"] = "；".join(reasons)
        else:
            item["standardized_rate"] = round(sum(c[2] for c in contributions), 6)
            # 权重合计已校验为 1，所以贡献之和就是标准化率；
            # 这里再核一遍，防止未来改权重校验时静默漂掉
            covered = sum(weights[s] for s, _, _ in contributions)
            if abs(covered - 1.0) > WEIGHT_TOLERANCE:
                item["standardized_rate"] = None
                item["status"] = "incomparable"
                item["reason"] = f"参与加权的层只覆盖权重 {round(covered, 6)}"
        group_rows.append(item)

    # 排序反转：粗率名次与标准化率名次不一致时显式标出来。
    # 这正是这个模块存在的理由，不标出来读者只会看粗率。
    comparable = [
        g for g in group_rows if g["standardized_rate"] is not None and g["crude_rate"] is not None
    ]
    reversal: list[str] = []
    if len(comparable) >= 2:
        by_crude = sorted(comparable, key=lambda g: g["crude_rate"], reverse=True)
        by_std = sorted(comparable, key=lambda g: g["standardized_rate"], reverse=True)
        if [g["group"] for g in by_crude] != [g["group"] for g in by_std]:
            reversal = [g["group"] for g in by_std]

    status = "ok"
    if not rows:
        status = "empty"
    elif duplicate_keys:
        status = "duplicate"
    elif invalid_counts or over_denominator:
        status = "invalid"
    elif not group_rows:
        status = "empty"
    elif all(g["standardized_rate"] is None for g in group_rows):
        status = "incomparable"

    result: dict[str, Any] = {
        "rows": group_rows,
        "strata": stratum_rows,
        "weights": {k: round(v, 6) for k, v in sorted(weights.items())},
        "status": status,
    }
    if reversal:
        result["ranking_reversal"] = reversal
        result["reason"] = (
            "按共同结构比较后名次发生变化，粗率的名次不能直接当结论"
        )
    elif duplicate_keys:
        result["duplicate_keys"] = duplicate_keys
        result["reason"] = "同一组同一层出现了多次，无法判断以哪一行为准"
    elif over_denominator:
        result["over_denominator"] = over_denominator
        result["reason"] = "成功数超过分母，上游字段可能传反了"
    elif invalid_counts:
        result["invalid_counts"] = invalid_counts
        result["reason"] = "有行的成功数或分母不是有效数字"
    elif status == "empty":
        result["reason"] = "没有可用的分层行"
    elif status == "incomparable":
        result["reason"] = "所有组都缺少正权重层，无法按同一结构比较"
    return result


class Module:
    module = "direct_standardization"

    PARAM_KEYS = (
        "group_field",
        "stratum_field",
        "success_field",
        "denominator_field",
        "weights",
        "rows",
        "data",
    )

    def build_query(self, definition: MetricDefinition, context: dict[str, Any]) -> Any:
        """标准化要的是**分层明细**，不是每组的合计率。

        合计之后结构信息就没了，再想按共同权重加权是做不到的。所以只在配置
        直接给了 ES 明细查询时才返回，否则交给上游。
        """
        params = definition.params or {}
        if params.get("rows") or params.get("data"):
            return None
        query = params.get("query")
        if isinstance(query, dict):
            return query
        return None

    def normalize(
        self, definition: MetricDefinition, response: dict[str, Any], context: dict[str, Any]
    ) -> dict[str, Any]:
        params = definition.params or {}
        group_field = str(params.get("group_field") or "group").strip()
        stratum_field = str(params.get("stratum_field") or "stratum").strip()
        success_field = str(params.get("success_field") or "successes").strip()
        denominator_field = str(params.get("denominator_field") or "denominator").strip()

        weights, weight_error = _normalize_weights(params.get("weights"))
        if weight_error:
            return {
                "rows": [],
                "strata": [],
                "weights": {},
                "status": "invalid_weights",
                "errors": [weight_error],
            }

        inputs = context.get("metric_inputs") or {}
        payload = params.get("rows") or params.get("data")
        if payload is None:
            for value in inputs.values():
                if _rows_of(value):
                    payload = value
                    break
        if payload is None and isinstance(response, dict):
            payload = response.get("hits", {}).get("hits") or response

        rows = _rows_of(payload)
        if not rows:
            return {
                "rows": [],
                "strata": [],
                "weights": {k: round(v, 6) for k, v in sorted(weights.items())},
                "status": "empty",
                "errors": ["没有可用的分层行 —— 直接标准化需要每组的层内成功数与分母"],
            }

        return _standardize(
            rows, group_field, stratum_field, success_field, denominator_field, weights
        )
