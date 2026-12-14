"""按组匹配目标与实绩，算达成进度和剩余缺口。

## 它在回答什么问题

「月末各门店还差多少单」「一家超额能否掩盖另一家的缺口」「耗时超出多少」。

这三问看着是一件事，其实是**两套口径**：

1. **总缺口**：总目标 − 总实际。超额的那家会把没达标的补上，
   所以它答的是「整体够不够」。
2. **逐组缺口**：每组只取「没达标的那部分」再相加，超额组的负缺口**不计入**。
   它答的是「还有几家要追、一共追多少」。

例如，甲 80/100（缺 20）、乙 60/50（超 10），
总目标 150、总实际 140 → 总缺口 10；逐组缺口之和是 **20**，不是 10。
两个数都写出来才对，只报一个必然误导人。

## 方向

`direction=lower`（默认）表示「实际 ≥ 目标算达标」，缺口取 `max(0, 目标−实际)`。
`direction=upper` 是反向（耗时、成本这类上限指标），缺口取 `max(0, 实际−目标)`，
达成率不适用 —— 上限指标超额就是超限，报「超限量」而不是「120%」。

## 必须守住的边界

- **缺值不是零。** 目标缺失或实绩缺失的组，单独计数并说明，绝不按 0 代入 ——
  目标当 0 会让达成率变成无穷，实绩当 0 会凭空造出一个大缺口。
- **零目标可以判定，但不能除。** 目标 0、实际 0 算达标；目标 0、实际 >0 算超额；
  达成率留空并说明「目标为零，比值无定义」。
- **单位冲突要能辨认。** 同一个 key 出现两个单位时，不做加总，报冲突。
- **比例和均值不直接相加。** 只有 `sum` 口径的指标能汇总，`ratio`/`mean`
  的逐组值不能相加成总目标 —— 那会得到 140/150 这种没有意义的分母。
- **重复键要报，不能悄悄取最后一行。** 同一期间同一分组出现两次，
  说明上游合并错了，随便取一个会让数字对不上账。
"""

from __future__ import annotations

from typing import Any

from terminator.config.schema import MetricDefinition

#: 汇总口径。只有 `sum` 的逐组值可以相加。
AGG_SUM = "sum"


def _number(value: Any) -> float | None:
    """转数字；转不了返回 None。

    布尔必须单独挡：`isinstance(True, int)` 为真，不挡的话 `flag: true`
    会变成 1，凭空造出一个「实际完成 1」的组。
    """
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


def _group_key(row: dict[str, Any], group_field: str) -> str:
    """分组键。空值统一成 `(未填)`，别让 None 和 "" 分成两组。"""
    if not group_field:
        return ""
    value = row.get(group_field)
    text = str(value).strip() if value is not None else ""
    return text or "(未填)"


def _attainment(
    actual: float,
    target: float,
    direction: str,
) -> dict[str, Any]:
    """单组的达标判定与缺口。

    返回 `{ok, gap, rate, status}`：

    - `gap` 恒为非负，含义随方向变（下限=还差多少，上限=超了多少）
    - `rate` 只在 `direction=lower` 且目标非零时有值；上限指标不报百分比，
      因为「耗时达成 140%」是句反话
    """
    if direction == "upper":
        # 上限指标：实际越小越好，超出目标才是问题
        over = actual - target
        gap = over if over > 0 else 0.0
        ok = over <= 0
        return {
            "ok": ok,
            "gap": round(gap, 6),
            "rate": None,
            "status": "over" if not ok else "ok",
        }

    short = target - actual
    gap = short if short > 0 else 0.0
    ok = short <= 0
    if target == 0:
        # 目标为零：能判定达没达标，但比值无定义。不写 0，也不写 inf。
        #
        # 这里的 `ok` 不能用上面的 `short <= 0` —— 目标 0、实际 5 时 short=-5
        # 会判成达标，而「目标为零却完成了 5」是超额，不是达标。零目标只有
        # 实际也为零才算刚好达标。
        return {
            "ok": actual <= 0,
            "gap": round(gap, 6),
            "rate": None,
            "status": "ok" if actual <= 0 else "no_target",
        }
    return {
        "ok": ok,
        "gap": round(gap, 6),
        "rate": round(actual / target, 6),
        "status": "ok" if ok else "short",
    }


def _attainment_rows(
    rows: list[dict[str, Any]],
    group_field: str,
    actual_field: str,
    target_field: str,
    direction: str,
    agg: str,
) -> dict[str, Any]:
    """把输入行变成逐组结果 + 两个口径的合计。"""
    groups: list[dict[str, Any]] = []
    seen: dict[str, int] = {}
    duplicates: list[str] = []
    missing_actual = 0
    missing_target = 0
    units: dict[str, str] = {}
    unit_conflict: list[str] = []

    for row in rows:
        key = _group_key(row, group_field)
        # 重复键：同一组出现两次，上游多半合并错了。记下来但不猜哪行对。
        if key in seen:
            duplicates.append(key)
            continue
        seen[key] = 1

        raw_actual = _number(row.get(actual_field))
        raw_target = _number(row.get(target_field))
        unit = str(row.get("unit") or "").strip()
        if unit:
            previous = units.get(key)
            if previous is not None and previous != unit:
                unit_conflict.append(key)
            else:
                units[key] = unit

        if raw_actual is None:
            missing_actual += 1
        if raw_target is None:
            missing_target += 1

        item: dict[str, Any] = {
            "group": key or "(全部)",
            "actual": raw_actual,
            "target": raw_target,
            "unit": unit,
        }
        if raw_actual is None or raw_target is None:
            # 缺任何一边都不算缺口 —— 缺值当 0 是最容易骗过自己的错
            item.update({"ok": None, "gap": None, "rate": None, "status": "missing"})
        else:
            item.update(_attainment(raw_actual, raw_target, direction))
        groups.append(item)

    # ---- 两个口径的合计 ----
    complete = [g for g in groups if g["actual"] is not None and g["target"] is not None]

    # 跨组单位不一致同样不能加总：「3 单 + 2 件 = 5」是没有意义的数。
    # 上面那个 `unit_conflict` 只抓「同一组出现两种单位」，抓不到这个 ——
    # 那是上游同一行的错，这是不同组之间的口径不一致，两种都要拦。
    distinct_units = {g["unit"] for g in complete if g.get("unit")}
    if len(distinct_units) > 1 and not unit_conflict:
        unit_conflict = sorted(distinct_units)

    # 逐组缺口：只加「没达标的那部分」，超额组贡献 0。
    # 这一列才是「还有几家要追」，不会被超额掩盖。
    per_group_gap = round(sum(g["gap"] or 0.0 for g in complete), 6)

    # 总缺口：目标之和 − 实际之和。超额在这里会抵消。
    summable = agg == AGG_SUM and not unit_conflict
    totals: dict[str, Any] = {
        "groups": len(groups),
        "complete": len(complete),
        "missing_actual": missing_actual,
        "missing_target": missing_target,
        "per_group_gap": per_group_gap,
        "failed_groups": sum(1 for g in complete if g["ok"] is False),
    }
    if summable and complete:
        sum_actual = sum(g["actual"] for g in complete)
        sum_target = sum(g["target"] for g in complete)
        totals["actual"] = round(sum_actual, 6)
        totals["target"] = round(sum_target, 6)
        if direction == "upper":
            total_over = sum_actual - sum_target
            totals["total_gap"] = round(total_over if total_over > 0 else 0.0, 6)
            totals["total_rate"] = None
        else:
            total_short = sum_target - sum_actual
            totals["total_gap"] = round(total_short if total_short > 0 else 0.0, 6)
            totals["total_rate"] = (
                round(sum_actual / sum_target, 6) if sum_target else None
            )
        if not sum_target and direction != "upper":
            totals["total_rate_status"] = "目标合计为零，总达成率无定义"
    elif complete:
        # 比例/均值不可加，或单位冲突 —— 明确说明，不硬算
        totals["total_gap"] = None
        totals["total_rate"] = None
        if unit_conflict:
            totals["total_gap_status"] = "存在单位冲突的组，不做合计"
        else:
            totals["total_gap_status"] = f"汇总口径为 {agg}，逐组值不可相加"

    status = "ok"
    if not rows:
        status = "empty"
    elif not complete:
        status = "insufficient"
    elif duplicates:
        status = "duplicate"

    result: dict[str, Any] = {
        "rows": groups,
        "totals": totals,
        "direction": direction,
        "agg": agg,
        "status": status,
    }
    if duplicates:
        result["duplicate_keys"] = duplicates
        result["reason"] = (
            "同一分组出现了多次，无法判断以哪一行为准；请先在上游按组去重"
        )
    elif unit_conflict:
        result["unit_conflict"] = unit_conflict
        result["reason"] = "同一分组出现两种单位，不能相加"
    elif status == "empty":
        result["reason"] = "没有可用输入行"
    elif status == "insufficient":
        result["reason"] = "所有行都缺少实际值或目标值，算不出缺口"
    return result


class Module:
    module = "target_attainment"

    PARAM_KEYS = (
        "group_field",
        "actual_field",
        "target_field",
        "target_rows",
        "direction",
        "agg",
        "rows",
        "data",
    )

    def build_query(self, definition: MetricDefinition, context: dict[str, Any]) -> Any:
        """达成率要的是**逐组明细**，不是聚合。

        分组之后目标就被压成一行了，没法再和逐组实际配对。所以这里只在
        配置直接给了 ES 明细查询时才返回，否则交给上游。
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
        actual_field = str(params.get("actual_field") or "actual").strip()
        target_field = str(params.get("target_field") or "target").strip()
        group_field = str(params.get("group_field") or "").strip()
        direction = str(params.get("direction") or "lower").strip().lower()
        if direction not in ("lower", "upper"):
            direction = "lower"
        agg = str(params.get("agg") or AGG_SUM).strip().lower()

        inputs = context.get("metric_inputs") or {}

        # 目标行可以从单独的上游来（`target_rows`），和实际行按组键合并。
        # 两套行各来自不同指标是常态：目标写在计划表里，实际在流水里。
        actual_payload = params.get("rows") or params.get("data")
        if actual_payload is None:
            for value in inputs.values():
                if _rows_of(value):
                    actual_payload = value
                    break
        if actual_payload is None and isinstance(response, dict):
            actual_payload = response.get("hits", {}).get("hits") or response

        actual_rows = _rows_of(actual_payload)
        if not actual_rows:
            return {
                "rows": [],
                "totals": {},
                "direction": direction,
                "agg": agg,
                "status": "empty",
                "errors": ["没有可用的实绩行 —— 达成率需要逐组的实际值与目标值"],
            }

        target_rows = _rows_of(params.get("target_rows"))
        if target_rows:
            # 按组键把目标贴到实绩行上。目标行里找不到的组保持缺失，
            # **不补零** —— 补零等于凭空宣布「这家目标为零、已完成」。
            target_by_key = {}
            for row in target_rows:
                key = _group_key(row, group_field)
                if key not in target_by_key:
                    target_by_key[key] = _number(row.get(target_field))
            merged: list[dict[str, Any]] = []
            for row in actual_rows:
                key = _group_key(row, group_field)
                merged.append(
                    {
                        **row,
                        actual_field: row.get(actual_field),
                        target_field: target_by_key.get(key),
                    }
                )
            actual_rows = merged

        return _attainment_rows(
            actual_rows, group_field, actual_field, target_field, direction, agg
        )
