"""成对数值的相关系数。

## 它在回答什么问题

「同一笔订单的等待时间与评分是否一起变化」，报告要交代两件事：
**有多少笔同时具备两个值**，以及**相关程度和方向**。

分别对两个字段求均值/分位数答不了这个 —— 那丢掉了配对信息。举个能骗过
人的例子：等待时间是 (0,1,2,3)、评分是 (5,4,3,2)，各自看都是单调的，
但只有**同一行**的两个值才有配对意义。少一行、多一行，系数就变了。

## 输入

同一观察行的两个数值字段。支持两种来源：

1. **明细行**：`context["metric_inputs"]` 里的 `rows`，每行两个字段都在
2. **已配好的上游**：同样形状，但值已经按唯一键对齐

## 输出

- `rows`：总体一行 + 每个分组一行，含
  `{pair, method, total, valid, excluded, r, status}`
- `excluded_pairs`：被排除的行数（任一列为空/非数值）
- `status`：`ok` / `insufficient`（有效对 < 3）/ `constant`（某一列恒定）/
  `empty`（没有可行输入）
- 系数为空时 `reason` 说明原因，**绝不写 0**

## 必须守住的边界

- **零是有效值。** 等待 0 分钟是真实观测，不能当缺失。只有 `None` / `""` /
  非数值才算缺。
- **禁止独立删空后按位置拼接。** 两列各自过滤完再对齐，会让第 5 行的等待
  配上第 6 行的评分 —— 系数看着还挺像回事。必须按**同一行**判定。
- **任一一列恒定时系数无定义**：分母为 0。返回空值 + `constant` 状态，
  不能写成「零相关」——「没关系」和「算不出来」是两件事。
- **有效对不足 3 个**：返回空值 + `insufficient`。样本太小算出来的 r 是噪声。
- 明确样本范围；**截断样本不能冒充全量**。
- 只描述相关，**不写因果**。「一起变化」不是「导致」。
"""

from __future__ import annotations

import math
from typing import Any

from terminator.config.schema import MetricDefinition

#: 少于这么多有效对就不出系数。3 是数学下限（2 点必然完美共线），
#: 但要给出有意义的 r 至少得有自由度。
MIN_PAIRS = 3


def _number(value: Any) -> float | None:
    """转成数字；转不了返回 None。

    布尔要挡掉：`isinstance(True, int)` 为真，不挡的话 `flag: true` 会变成 1
    参与相关计算，凭空制造一对样本。
    """
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, str):
        text = value.strip()
        if not text:
            return None
        try:
            return float(text)
        except ValueError:
            return None
    try:
        return float(value)
    except (TypeError, ValueError):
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


def _pearson(pairs: list[tuple[float, float]]) -> tuple[float | None, str]:
    """Pearson r。返回 `(系数, 状态说明)`。

    两种数学上算不出来的情况分开返回，因为它们的修法完全不同：
    - `constant`：某一列没有方差 → 换列，或者换观察口径
    - `insufficient`：样本太少 → 扩大范围
    """
    n = len(pairs)
    if n < MIN_PAIRS:
        return None, "insufficient"
    xs = [pair[0] for pair in pairs]
    ys = [pair[1] for pair in pairs]
    mean_x = sum(xs) / n
    mean_y = sum(ys) / n
    dx = [value - mean_x for value in xs]
    dy = [value - mean_y for value in ys]
    var_x = sum(value * value for value in dx)
    var_y = sum(value * value for value in dy)
    if var_x <= 0 or var_y <= 0:
        return None, "constant"
    cov = sum(a * b for a, b in zip(dx, dy))
    r = cov / math.sqrt(var_x * var_y)
    # 浮点误差可能给出 1.0000000000000002
    r = max(-1.0, min(1.0, r))
    return round(r, 6), "ok"


def _pair_stats(
    rows: list[dict[str, Any]], field_x: str, field_y: str, label: str
) -> dict[str, Any]:
    """对一组行算配对统计。

    **逐行判定**：同一行两列都能转成数字才进 `pairs`。这是整个模块最容易
    写错的地方 —— 一旦写成「先把 x 列过滤出来、再把 y 列过滤出来」，配对
    就错位了，而且结果看着依然合理。
    """
    pairs: list[tuple[float, float]] = []
    for row in rows:
        x = _number(row.get(field_x))
        y = _number(row.get(field_y))
        if x is None or y is None:
            continue
        pairs.append((x, y))

    total = len(rows)
    valid = len(pairs)
    r, status = _pearson(pairs)
    result: dict[str, Any] = {
        "pair": f"{field_x} × {field_y}",
        "group": label,
        "method": "pearson",
        "total": total,
        "valid": valid,
        "excluded": total - valid,
        "r": r,
        "status": status,
    }
    if status == "constant":
        result["reason"] = "至少一列在有效样本里没有变化，分母为零，系数无定义"
    elif status == "insufficient":
        result["reason"] = f"有效对只有 {valid} 个，少于 {MIN_PAIRS} 个不出系数"
    return result


class Module:
    module = "pairwise_correlation"

    PARAM_KEYS = (
        "field_x",
        "field_y",
        "group_field",
        "rows",
        "data",
    )

    def build_query(self, definition: MetricDefinition, context: dict[str, Any]) -> Any:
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
        field_x = str(params.get("field_x") or "").strip()
        field_y = str(params.get("field_y") or "").strip()
        group_field = str(params.get("group_field") or "").strip()

        if not field_x or not field_y:
            return {
                "rows": [],
                "status": "empty",
                "errors": ["缺少 field_x 或 field_y —— 算不出成对样本"],
            }

        inputs = context.get("metric_inputs") or {}
        payload = params.get("rows") or params.get("data")
        if payload is None:
            # 上游只给了一个指标名时，取第一个能取到行的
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
                "status": "empty",
                "errors": ["没有可用的明细行 —— 相关系数需要逐行的配对值"],
            }

        result_rows = [_pair_stats(rows, field_x, field_y, "")]

        if group_field:
            buckets: dict[str, list[dict[str, Any]]] = {}
            for row in rows:
                key = row.get(group_field)
                label = str(key).strip() if key is not None else "(未填)"
                buckets.setdefault(label or "(未填)", []).append(row)
            for label in sorted(buckets):
                result_rows.append(
                    _pair_stats(buckets[label], field_x, field_y, label)
                )

        overall = result_rows[0]
        return {
            "rows": result_rows,
            "pair": overall["pair"],
            "method": "pearson",
            "total": overall["total"],
            "valid": overall["valid"],
            "excluded": overall["excluded"],
            "r": overall["r"],
            "status": overall["status"],
            **({"reason": overall["reason"]} if "reason" in overall else {}),
            "grouped": bool(group_field),
        }
