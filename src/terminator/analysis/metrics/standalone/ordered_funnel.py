"""有序转化漏斗。

## 它在回答什么问题

「从浏览到加购再到付款，真正按顺序走完的人有多少？在哪一步流失最多？」

**并排放三个计数答不了这个**：浏览 1000、加购 300、付款 100，不等于有 100 人
按这个顺序走完 —— 可能加购的人里有一半从没浏览过（直接点了收藏），也可能有人
付款之后才浏览。计数之间没有时序关系，合在一起就成了编故事。

所以这里按**实体**逐个走事件流，要求步骤时间**严格递增**。

## 规则

- **每个实体只按首次符合的起点计一次**：先浏览三次再付款，算一次浏览，不是三次。
- **后续步骤必须时间严格递增**：同一秒的两条不算「先浏览后加购」，
  时间戳相同时无法判定先后，宁可不算。
- **允许无关事件穿插**：浏览 → 看评论 → 加购 是有效的。
- **不能跨实体拼接**：甲的浏览 + 乙的加购不算一次转化。
- **明确窗口端点和观察期**：观察期不足要标出来（`truncated`），不能假装
  「没人转化」是「全都流失了」。

## 输出

`rows` 每步一行：`{step, step_index, count, dropped, drop_rate, cumulative_rate}`
- 第一步没有上一步，`dropped` / `drop_rate` 留空（**不是 0**）
- `cumulative_rate` 是相对第一步的累计转化率

## 必须守住的边界

- **首步分母为零时不填率**，留空（0/0 无定义）。
- **缺实体键或无效时间要报排除数**，不能静默丢弃 —— 丢掉会让首步人数虚高、
  后面每一步的率都跟着错。
- 丢失的实体不参与后续任何一步（它连起点都不成立）。
- 只统计，**不推断因果**。「第二步流失 50%」不是「因为加购按钮难找」。
"""

from __future__ import annotations

from typing import Any

from terminator.config.schema import MetricDefinition


def _number(value: Any) -> float | None:
    """把可能是字符串/None/布尔的值转成数字。布尔要挡（`isinstance(True,int)`）。"""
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


def _ts(value: Any) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    number = _number(value)
    if number is not None:
        return number
    if not isinstance(value, str):
        return None
    text = value.strip()
    if not text:
        return None
    from datetime import datetime

    try:
        return datetime.fromisoformat(text.replace("Z", "+00:00")).timestamp()
    except ValueError:
        pass
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d", "%Y/%m/%d %H:%M:%S", "%Y/%m/%d"):
        try:
            return datetime.strptime(text, fmt).timestamp()
        except ValueError:
            continue
    return None


def _step_matches(row: dict[str, Any], step: dict[str, Any]) -> bool:
    """这一行是否满足某一步的条件。

    条件写法：`{field: value}` 的**等值**匹配。空条件表示「任何事件都算」，
    那是「入口步」的常见写法（先有任一事件，再看后面的具体动作）。
    """
    condition = step.get("match")
    if not isinstance(condition, dict) or not condition:
        return True
    for key, expected in condition.items():
        actual = row.get(key)
        if isinstance(expected, (list, tuple)):
            if actual not in expected:
                return False
        elif actual != expected:
            return False
    return True


def _run_funnel(
    rows: list[dict[str, Any]],
    entity_key: str,
    time_key: str,
    steps: list[dict[str, Any]],
    window_seconds: float | None,
) -> tuple[list[int], int, int, int]:
    """按实体逐个走事件流，返回每一步的去重人数与排除统计。

    **一次遍历一个实体**：同一实体的事件按时间排序后贪心匹配 —— 找到第 1 步
    之后再找第 2 步，且第 2 步的时间必须**严格大于**第 1 步。重复操作因为
    不满足「严格大于」而自然不增人数。

    返回 `(counts, missing_key, bad_time, truncated)`。
    """
    by_entity: dict[str, list[dict[str, Any]]] = {}
    missing_key = 0
    bad_time = 0

    for row in rows:
        entity = row.get(entity_key)
        if entity is None or (isinstance(entity, str) and not entity.strip()):
            missing_key += 1
            continue
        stamp = _ts(row.get(time_key))
        if stamp is None:
            bad_time += 1
            continue
        by_entity.setdefault(str(entity), []).append({**row, "__ts": stamp})

    counts = [0] * len(steps)
    truncated = 0

    for events in by_entity.values():
        events.sort(key=lambda e: e["__ts"])
        cursor = 0
        reached = 0
        start_ts: float | None = None
        expired = False
        for index, step in enumerate(steps):
            found = False
            while cursor < len(events):
                event = events[cursor]
                cursor += 1
                if not _step_matches(event, step):
                    continue
                # 后续步骤要严格晚于起点；第一步不受限。
                if index > 0 and start_ts is not None and event["__ts"] <= start_ts:
                    continue
                if index == 0:
                    start_ts = event["__ts"]
                # 窗口：只约束「起点之后多久内走完」。超窗就到此为止 ——
                # 不能跳过它去找更晚的事件，那等于把窗口悄悄放宽。
                if window_seconds is not None and start_ts is not None:
                    if event["__ts"] - start_ts > window_seconds:
                        expired = True
                        break
                found = True
                break
            if expired or not found:
                break
            reached = index + 1
        for index in range(reached):
            counts[index] += 1
        # 走了几步但没走完，且配了窗口 → 观察期可能不足
        if expired and 0 < reached < len(steps):
            truncated += 1

    return counts, missing_key, bad_time, truncated


class Module:
    module = "ordered_funnel"

    PARAM_KEYS = (
        "entity_key",
        "time_key",
        "steps",
        "window_seconds",
        "rows",
        "data",
    )

    def build_query(self, definition: MetricDefinition, context: dict[str, Any]) -> Any:
        """漏斗要**明细**。三个计数聚合拼不出时序关系，所以这里不生成聚合查询。"""
        return None

    def normalize(
        self, definition: MetricDefinition, response: dict[str, Any], context: dict[str, Any]
    ) -> dict[str, Any]:
        params = definition.params or {}
        entity_key = str(params.get("entity_key") or "").strip()
        time_key = str(params.get("time_key") or "").strip()
        steps = params.get("steps") or []
        if not isinstance(steps, list):
            steps = []

        errors: list[str] = []
        if not entity_key:
            errors.append("缺少 entity_key —— 无法按实体去重")
        if not time_key:
            errors.append("缺少 time_key —— 无法判断步骤先后")
        if len(steps) < 2:
            errors.append("steps 至少要有两步才叫漏斗")
        if errors:
            return {"rows": [], "errors": errors, "step_count": len(steps)}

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
            return {
                "rows": [],
                "errors": ["没有可用的明细行 —— 漏斗需要逐条事件，不是聚合计数"],
                "step_count": len(steps),
            }

        window = _number(params.get("window_seconds"))
        if window is not None and window <= 0:
            window = None

        counts, missing_key, bad_time, truncated = _run_funnel(
            rows, entity_key, time_key, steps, window
        )

        first = counts[0]
        out_rows: list[dict[str, Any]] = []
        for index, step in enumerate(steps):
            label = str(step.get("name") or step.get("label") or "step_%d" % (index + 1))
            count = counts[index]
            previous = counts[index - 1] if index > 0 else None
            # 第一步没有上一步：dropped / drop_rate 留空，**不是 0**。
            dropped = None if previous is None else previous - count
            drop_rate = None
            if previous is not None and previous > 0:
                drop_rate = round(dropped * 100.0 / previous, 2)
            cumulative = None
            if first > 0:
                cumulative = round(count * 100.0 / first, 2)
            out_rows.append(
                {
                    "step": label,
                    "step_index": index + 1,
                    "count": count,
                    "dropped": dropped,
                    "drop_rate": drop_rate,
                    "cumulative_rate": cumulative,
                }
            )

        entities = {str(r.get(entity_key)) for r in rows if r.get(entity_key) is not None}
        return {
            "rows": out_rows,
            "step_count": len(steps),
            "entity_count": len(entities),
            "missing_key": missing_key,
            "bad_time": bad_time,
            "truncated": truncated,
            "final_rate": out_rows[-1]["cumulative_rate"] if out_rows else None,
            "window_seconds": window,
        }
