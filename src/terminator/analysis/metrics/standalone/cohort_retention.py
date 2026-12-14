"""同期群留存。

## 它在回答什么问题

「一月首次参与的用户，二月和三月分别有多少人回来？二月的新用户是否已经有
足够长的观察期？」

留存和漏斗是两件事，**不能套用**：漏斗要求步骤连续且严格递增，而留存允许
中断后回来（一月来、二月没来、三月来了，仍算留存）。用漏斗算留存会把
「跳过一个月」的人错判成流失。

## 规则

- **每人只入一组**：按首次参与期归组，之后无论来多少次都不换组。
- **固定以原组人数为分母**：不留存的月份只让分子变小，分母不动 ——
  分母随月份缩水会让留存率虚高。
- **每期去重**：同一个月来三次算一个人。
- **未到期不能填率**： 区分 complete -o bashdefault -o default -o nospace -F __git_wrap__gitk_main gitk
complete -o bashdefault -o default -o nospace -F __git_wrap__git_main git / 。
  二月组看第 2 个月，如果观察期还没到，那一格是「还不知道」，**不是 0%**。
- **历史不足只能标为窗口内首次**：拿不到更早的数据时，第一次出现不等于
  真的第一次参与，要标 。

## 输出

长表 ：
-  从 0 起（0 = 入组当期，恒为 100%）
-  时  留空，**不是 0**
- 已完整观察且无人回访 → （这是真的零，和「还不知道」不同）

## 必须守住的边界

- **0% 和「未到期」必须能看到区别**。二月组两格要能区分
  0% 与未到期。
- 缺实体键/无效时间要报排除数。
- 只统计，**不推断因果**。
"""

from __future__ import annotations

from typing import Any

from terminator.config.schema import MetricDefinition


def _number(value: Any) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _rows_of(payload: Any) -> list[dict[str, Any]]:
    if isinstance(payload, list):
        return [row for row in payload if isinstance(row, dict)]
    if not isinstance(payload, dict):
        return []
    for key in ("rows", "items", "hits", "data"):
        value = payload.get(key)
        if isinstance(value, list):
            return [row for row in value if isinstance(row, dict)]
        if isinstance(value, dict):
            nested = _rows_of(value)
            if nested:
                return nested
    return []


def _period_of(value: Any) -> str | None:
    """把时间值归一成  期字符串。

    数字按 Unix 秒处理；字符串取前 7 位（ /  / 
    都能对上）。解析不了返回 None —— 不猜。
    """
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        from datetime import datetime, timezone

        return datetime.fromtimestamp(float(value), tz=timezone.utc).strftime("%Y-%m")
    if not isinstance(value, str):
        return None
    text = value.strip().replace("/", "-")
    if len(text) < 7:
        return None
    head = text[:7]
    if len(head) == 7 and head[4] == "-" and head[:4].isdigit() and head[5:].isdigit():
        return head
    # ISO 带时区等写法
    from datetime import datetime

    try:
        return datetime.fromisoformat(value.strip().replace("Z", "+00:00")).strftime("%Y-%m")
    except ValueError:
        return None


def _month_index(period: str) -> int | None:
    """ → 从纪元起的月序，用来算期龄。"""
    try:
        year, month = period.split("-")
        return int(year) * 12 + int(month) - 1
    except (ValueError, AttributeError):
        return None


class Module:
    module = "cohort_retention"

    PARAM_KEYS = (
        "entity_key",
        "time_key",
        "rows",
        "data",
        "max_age",
        "observation_end",
    )

    def build_query(self, definition: MetricDefinition, context: dict[str, Any]) -> Any:
        """留存要明细（谁在哪期出现过），聚合计数算不出来。"""
        return None

    def normalize(
        self, definition: MetricDefinition, response: dict[str, Any], context: dict[str, Any]
    ) -> dict[str, Any]:
        params = definition.params or {}
        entity_key = str(params.get("entity_key") or "").strip()
        time_key = str(params.get("time_key") or "").strip()

        errors: list[str] = []
        if not entity_key:
            errors.append("缺少 entity_key —— 无法按人归组")
        if not time_key:
            errors.append("缺少 time_key —— 无法确定入组期")
        if errors:
            return {"rows": [], "errors": errors}

        inputs = context.get("metric_inputs") or {}
        payload = params.get("rows") or params.get("data")
        if payload is None:
            for value in inputs.values():
                if _rows_of(value):
                    payload = value
                    break
        if payload is None and isinstance(response, dict):
            payload = response

        rows = _rows_of(payload)
        if not rows:
            return {"rows": [], "errors": ["没有可用的明细行"]}

        max_age = _number(params.get("max_age"))
        max_age = int(max_age) if max_age is not None and max_age >= 0 else None
        observation_end = _period_of(params.get("observation_end")) if params.get("observation_end") else None
        end_index = _month_index(observation_end) if observation_end else None

        # 每人每期只算一次
        seen: dict[str, set[str]] = {}
        missing_key = 0
        bad_time = 0
        for row in rows:
            entity = row.get(entity_key)
            if entity is None or (isinstance(entity, str) and not entity.strip()):
                missing_key += 1
                continue
            period = _period_of(row.get(time_key))
            if period is None:
                bad_time += 1
                continue
            seen.setdefault(str(entity), set()).add(period)

        if not seen:
            return {
                "rows": [],
                "missing_key": missing_key,
                "bad_time": bad_time,
                "errors": ["没有一行同时有实体键和有效时间"],
            }

        # 每人归入首次出现的那一期
        cohort_of: dict[str, str] = {}
        for entity, periods in seen.items():
            cohort_of[entity] = min(periods)

        cohorts: dict[str, set[str]] = {}
        for entity, cohort in cohort_of.items():
            cohorts.setdefault(cohort, set()).add(entity)

        periods_by_cohort: dict[str, set[int]] = {}
        for entity, periods in seen.items():
            cohort = cohort_of[entity]
            bucket = periods_by_cohort.setdefault(cohort, set())
            for period in periods:
                index = _month_index(period)
                if index is not None:
                    bucket.add(index)

        out_rows: list[dict[str, Any]] = []
        for cohort in sorted(cohorts):
            base = _month_index(cohort)
            if base is None:
                continue
            size = len(cohorts[cohort])
            ages = periods_by_cohort.get(cohort, set())
            top_age = max(ages) - base if ages else 0
            if end_index is not None:
                top_age = max(top_age, end_index - base)
            if max_age is not None:
                top_age = max(top_age, int(max_age))
            else:
                # 没配 max_age 时至少给一期「未到期」，让 pending 可见
                top_age = max(top_age, (end_index - base + 1) if end_index is not None else 1)
            top_age = max(top_age, 0)
            for age in range(0, top_age + 1):
                retained = sum(
                    1 for entity in cohorts[cohort]
                    if (base + age) in {_month_index(p) for p in seen[entity]}
                )
                status = "complete"
                if end_index is not None and base + age > end_index:
                    status = "pending"
                rate = None
                if status == "complete" and size > 0:
                    rate = round(retained * 100.0 / size, 2)
                out_rows.append(
                    {
                        "cohort": cohort,
                        "age": age,
                        "cohort_size": size,
                        "retained": retained if status == "complete" else None,
                        "retention_rate": rate,
                        "observation_status": status,
                    }
                )

        return {
            "rows": out_rows,
            "cohort_count": len(cohorts),
            "entity_count": len(seen),
            "missing_key": missing_key,
            "bad_time": bad_time,
            "observation_end": observation_end,
        }
