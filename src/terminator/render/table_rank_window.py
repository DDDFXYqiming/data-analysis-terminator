"""Select a bounded, auditable slice of an exact one-object-per-row body result."""
from __future__ import annotations

from dataclasses import dataclass
import json
import math
import re

from terminator.render.table_rows import filter_rows, row_predicate

_KEY = re.compile(r"[A-Za-z_][A-Za-z0-9_-]*")
_MAX_POSITION = 100_000
_SAFE_INTEGER = 2**53 - 1
_INCOMPATIBLE = ("nested", "table_view", "province_column", "business_rank", "business_sample_id",
                 "detail_fields", "ledger_only")


@dataclass(frozen=True)
class RankWindow:
    start: int
    stop: int | None
    ties: str
    identity: str
    measure: str
    descending: bool


@dataclass(frozen=True)
class RankSelection:
    rows: list[dict]
    note: str


def _key(value):
    return isinstance(value, str) and bool(_KEY.fullmatch(value))


def rank_window(block: dict) -> RankWindow | None:
    raw = block.get("table_rank_window")
    if raw is None:
        return None
    if (block.get("type", "table") != "table" or any(block.get(k) for k in _INCOMPATIBLE)
            or not _key(block.get("rows"))):
        raise ValueError("排名区间需要明确的普通正文结果集，不与分组视图、下钻或仅台账混用")
    order = block.get("table_order")
    if (not isinstance(order, dict) or set(order) != {"key", "direction"} or not _key(order["key"])
            or order["direction"] not in ("asc", "desc")):
        raise ValueError("排名区间必须先选数值排序列和方向")
    if not isinstance(raw, dict) or set(raw) - {"start", "stop", "ties", "identity"}:
        raise ValueError("排名区间配置无效")
    start, stop, ties, identity = raw.get("start"), raw.get("stop"), raw.get("ties"), raw.get("identity")
    if (type(start) is not int or not 1 <= start <= _MAX_POSITION
            or stop is not None and (type(stop) is not int or not start <= stop <= _MAX_POSITION)):
        raise ValueError("排名区间须在 1 至 100000 之间，结束位次不能小于起始位次")
    if ties not in ("position", "competition") or not _key(identity) or identity == order["key"]:
        raise ValueError("请选择并列规则，并明确与数值排序列不同的稳定对象键")
    if "row_filter" in block:
        row_predicate(block["row_filter"])
    return RankWindow(start, stop, ties, identity, order["key"], order["direction"] == "desc")


def validate_rank_windows(render: dict) -> None:
    content = render.get("content_templates")
    templates = content.get("sections") if isinstance(content, dict) else None
    if not isinstance(templates, dict):
        return

    def visit(block):
        if not isinstance(block, dict):
            return
        rank_window(block)
        if block.get("type") == "row":
            for child in block.get("blocks") or ():
                visit(child)

    for config in templates.values():
        if isinstance(config, dict):
            for item in config.get("blocks") or ():
                visit(item)


def _complete(data, name, rows):
    coverage = data.get("rowset_coverage")
    if (data.get("_error") or data.get("truncated") is True or data.get("approximate") is True
            or data.get("complete") is False or (isinstance(coverage, dict) and coverage.get(name) == "limited")):
        return False
    if name == "items":
        return (data.get("engine") in ("duckdb", "elasticsearch") and data.get("complete") is True
                and data.get("approximate") is False and type(data.get("groups")) is int
                and data["groups"] == len(rows))
    if name == "ranking":
        return (data.get("rankSeries") is True and data.get("status") == "ok"
                and type(data.get("ranked")) is int and data["ranked"] == len(rows))
    return False


def _identity(value):
    if (type(value) in (int, float) and abs(value) <= _SAFE_INTEGER
            and math.isfinite(value) and int(value) == value):
        return 0, int(value)
    if isinstance(value, str) and value.strip():
        # Match Web lookup/sorting without relying on a runtime or user locale.
        return 1, value.encode("utf-16-be", "surrogatepass")
    return None


def _join_issue(data, rows, plan):
    from terminator.analysis.metrics.result_contract import composition_coverage

    marker = data.get("_join_view")
    try:
        shape = json.loads(marker) if isinstance(marker, str) and len(marker) <= 8_192 else None
    except ValueError:
        shape = None
    coverage = data.get("rowset_coverage")
    if (not isinstance(shape, dict) or not isinstance(coverage, dict) or coverage.get("rows") != "complete"
            or data.get("complete") is not True or composition_coverage(data, "rows") != "complete"
            or not (data.get("status") == ("ok" if rows else "empty"))
            or type(shape.get("rowCount")) is not int or shape["rowCount"] != len(rows)):
        return "缺少一致的完整关联证据，或结果已截断、近似、不可用；请重新计算。"
    keys, measures = shape.get("keys"), shape.get("measures")
    if not isinstance(keys, list) or len(keys) != 1:
        return "关联结果为多列身份或未发布身份；排名区间目前不支持省略父键。"
    if keys != [plan.identity] or not isinstance(measures, list) or plan.measure not in measures:
        return "仅可选关联公开的完整身份键和数值度量。"
    counts = data.get("joinCounts")
    if (not isinstance(counts, dict) or any(type(counts.get(k)) is not int or counts[k] != 0
                                            for k in ("leftEmpty", "rightEmpty"))):
        return "任一来源有空身份键，或未确认空键计数，未排位。"
    identities = set()
    for row in rows:
        identity = _identity(row.get(plan.identity))
        if identity is None or identity in identities:
            return "关联行的稳定对象键为空、重复或精度不受支持，未排位。"
        if plan.measure not in row:
            return "关联行缺少已发布排序度量，未排位。"
        identities.add(identity)
    return None


def select_rank_window(data: dict, block: dict) -> RankSelection | None:
    plan = rank_window(block)
    if plan is None:
        return None
    if any(data.get(key) for key in ("pivotSeries", "calendarSeries", "scopeSeries", "businessRanking",
                                    "businessSubtable", "_column_placeholders")):
        return RankSelection([], "该结果包含专用视图或小计，不能按单个对象截排名区间。")
    source = data.get(block["rows"])
    if not isinstance(source, list) or not all(isinstance(row, dict) for row in source):
        return RankSelection([], "没有取得配置的普通结果集，未回退到其他结果。")
    if block["rows"] == "rows":
        if reason := _join_issue(data, source, plan):
            source_label = block.get("metric")
            label = f"{source_label} / rows" if _key(source_label) else "rows"
            return RankSelection([], f"来源「{label}」：{reason}")
    elif not _complete(data, block["rows"], source):
        return RankSelection([], "来源已截断、近似或覆盖未知，未对部分结果排位。")
    rows = filter_rows(source, block["row_filter"]) if "row_filter" in block else source
    found, records = set(), []
    nulls = invalid = 0
    for row in rows:
        identity = _identity(row.get(plan.identity))
        if identity is None or identity in found:
            return RankSelection([], "稳定对象键缺失、重复或精度不受支持，未排位；请先生成一对象一行的结果。")
        found.add(identity)
        value = row.get(plan.measure)
        if value is None or value == "":
            nulls += 1
        elif type(value) not in (int, float) or abs(value) > _SAFE_INTEGER or not math.isfinite(value):
            invalid += 1
        else:
            records.append((value, identity, row))
    records.sort(key=lambda item: ((-item[0] if plan.descending else item[0]), item[1]))

    selected = []
    last = None
    rank = 0
    for position, (value, _, row) in enumerate(records, 1):
        if value != last:
            rank, last = position, value
        place = rank if plan.ties == "competition" else position
        if place >= plan.start and (plan.stop is None or place <= plan.stop):
            selected.append(row)

    count = len(records)
    start, stop = plan.start, plan.stop
    mode = "并列同名次、后续跳号" if plan.ties == "competition" else "按位置、同分用稳定对象键分段"
    note = f"排名区间：第 {start} 至 {stop if stop is not None else '末'} 位，{mode}；可排 {count} 个对象，实际展示 {len(selected)} 行。"
    if nulls:
        note += f" 排序值空白 {nulls} 个，不按 0 排位。"
    if invalid:
        note += f" 排序值非有效数值 {invalid} 个，未排位。"
    if not count:
        note += " 当前没有可排位对象。"
    elif start > count or stop is not None and stop > count:
        note += " 当前结果不足所设位次，不补行。"
    elif not selected:
        note += " 所选名次处于并列跳号空档。"
    if plan.ties == "position" and any(
        0 < i < count and records[i - 1][0] == records[i][0] for i in (start - 1, stop or count)
    ):
        note += " 此区间边界有同分对象，按稳定对象键分开。"
    return RankSelection(selected, note)
