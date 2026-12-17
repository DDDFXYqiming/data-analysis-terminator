"""Keep the source table separate from rankings computed from explicitly mapped evidence."""

from __future__ import annotations

import hashlib
import re
from typing import Literal

from pydantic import BaseModel, Field

from terminator.report_materials import inspect_material

REPORT_ALIASES = {
    "store": {"门店", "门店名称", "店名", "门店简称", "store", "store_name"},
    "orders": {
        "有效订单",
        "有效订单数",
        "有效订单量",
        "订单数",
        "有效订单（单）",
        "订单量",
        "orders",
        "valid_orders",
    },
    "days": {"营业天数", "经营天数", "开业天数", "营业天数（天）", "operating_days", "open_days", "days"},
}
FILE_ALIASES = {
    "store": REPORT_ALIASES["store"],
    "order": {"订单号", "订单编号", "订单id", "order_id", "order_no"},
    "status": {"取消状态", "订单状态", "状态", "status", "order_status"},
    "days": REPORT_ALIASES["days"],
}
TOTAL = re.compile(r"^(?:合计|总计|小计|汇总|全区|总数)(?=$|[：:\s（(])")


class StoreMapping(BaseModel):
    store: str = Field(min_length=1, max_length=256)
    order: str = Field(min_length=1, max_length=256)
    days: str = Field(min_length=1, max_length=256)
    status: str = Field(min_length=1, max_length=256)
    cancelled: str = Field(min_length=1, max_length=80)


class StoreRow(BaseModel):
    name: str
    orders: int
    days: int


class OriginalStoreTable(BaseModel):
    index: int
    position: str
    headers: list[str]
    suggested: dict[str, int]


class StoreProjection(BaseModel):
    rows: list[StoreRow]
    totals: list[list[str]]
    footnotes: list[str]
    orders: int


class StoreRun(BaseModel):
    revision: int = Field(ge=0)
    original: int
    original_columns: dict[str, int]
    original_month: str
    month: str = ""
    mapping: StoreMapping | None = None
    sort: Literal["orders", "days", "store"] = "orders"


class StoreOutcome(BaseModel):
    original: StoreProjection
    computed: list[StoreRow] = []
    total: int = 0
    facts: list[str] = []
    issues: list[str] = []
    read: int = 0


class StoreReview(BaseModel):
    revision: int
    sources: list[OriginalStoreTable]
    columns: list[str]
    suggested: dict[str, str]
    periods: list[str]
    config: StoreRun | None = None
    outcome: StoreOutcome | None = None
    adopted: Literal["original", "computed", "pending"] = "pending"
    stale: bool = False


class StoreAdopt(BaseModel):
    revision: int = Field(ge=0)
    choice: Literal["original", "computed", "pending"]


def unique_labels(columns, aliases):
    matches = {
        k: [i for i, h in enumerate(columns) if h.strip().casefold() in names] for k, names in aliases.items()
    }
    return {k: v[0] for k, v in matches.items() if len(v) == 1}


def source_tables(blocks):
    return [
        OriginalStoreTable(
            index=i,
            position=b["position"],
            headers=b["rows"][0],
            suggested=unique_labels(b["rows"][0], REPORT_ALIASES),
        )
        for i, b in enumerate(blocks)
        if len(b["rows"]) > 1
    ]


def integer(v):
    v = v.strip().replace(",", "").replace("，", "")
    if not re.fullmatch(r"\d{1,12}", v):
        raise ValueError
    return int(v)


def historical(blocks, index, columns):
    if not 0 <= index < len(blocks) or len(blocks[index]["rows"]) < 2:
        raise ValueError("请选择原件中的表格")
    data = blocks[index]["rows"]
    if (
        set(columns) != set(REPORT_ALIASES)
        or len(set(columns.values())) != 3
        or not all(0 <= i < len(data[0]) for i in columns.values())
    ):
        raise ValueError("请明确映射原表的门店、订单和营业天数三列")
    rows = []
    totals = []
    footnotes = []
    for raw in data[1:]:

        def get(c, raw=raw):
            return raw[columns[c]].strip() if len(raw) > columns[c] else ""

        name = get("store")
        if TOTAL.search(name):
            totals.append(raw)
            continue
        if name.startswith(("注", "备注", "说明")) or (not get("orders") and not get("days")):
            footnotes.append(" · ".join(x for x in raw if x))
            continue
        try:
            if not name:
                raise ValueError
            rows.append(StoreRow(name=name, orders=integer(get("orders")), days=integer(get("days"))))
        except ValueError as exc:
            raise ValueError("原表有无法匹配的门店、订单数或营业天数，请核对映射") from exc
    for b in blocks[index + 1 : index + 4]:
        if b["level"] or b["rows"]:
            break
        if b["text"].lstrip().startswith(("注：", "注:", "备注：", "表注：")):
            footnotes.append(b["original"])
    if not rows or len({r.name for r in rows}) != len(rows):
        raise ValueError("原表没有可读的门店明细，或门店重名，不能擅自归并")
    return StoreProjection(
        rows=rows, totals=totals, footnotes=[x for x in footnotes if x], orders=sum(r.orders for r in rows)
    )


def compute_ranking(month, data, mapping, sort):
    requested = (mapping.store, mapping.order, mapping.days, mapping.status)
    used = set()
    active = {}
    cancelled = set()
    daysets = {}
    facts = []
    issues = []
    read = 0
    for name, raw in data:
        current = {}
        seen_rows = 0

        def on_row(label, header, values, current=current, read_before=read):
            nonlocal seen_rows
            seen_rows += 1
            if read_before + seen_rows > 250_000:
                raise ValueError("一次最多试算 25 万行，请缩小附件范围")
            if label not in current:
                indexes = (
                    tuple(header.index(k) for k in requested) if all(k in header for k in requested) else ()
                )
                current[label] = (indexes, {}, set(), {}, set())
            indexes, orders, void, days, errors = current[label]
            if not indexes:
                errors.add("缺少所选字段：" + "、".join(k for k in requested if k not in header))
                return
            store, order, days_text, status = (values[i] for i in indexes)
            try:
                if not store or not order or not status:
                    raise ValueError
                n = integer(days_text)
            except ValueError:
                errors.add("门店、订单号、营业天数或状态缺失，或天数不是非负整数")
                return
            key = hashlib.sha256(order.encode()).digest()
            if status.casefold() == mapping.cancelled.strip().casefold():
                void.add(key)
            else:
                if key in orders and orders[key] != store:
                    errors.add("同一有效订单关联多个门店")
                orders[key] = store
                days.setdefault(store, set()).add(n)

        try:
            tables = inspect_material(name, raw, on_row=on_row)
        except (UnicodeError, ValueError) as exc:
            issues.append(f"{name}：{exc}")
            continue
        for t in tables:
            if not t.rows or t.signature in used:
                continue
            used.add(t.signature)
            read += t.rows
            facts.append(t.name)
            if t.undated or t.months != [month]:
                issues.append(f"{t.name}：有错月、混月或缺失日期")
            _, orders, void, days, errors = current[t.name]
            if any(key in active and active[key] != store for key, store in orders.items()):
                issues.append(f"{t.name}：同一有效订单跨表关联多个门店")
            issues.extend(f"{t.name}：{err}" for err in sorted(errors))
            active.update(orders)
            cancelled.update(void)
            for store, values in days.items():
                daysets.setdefault(store, set()).update(values)
    if not facts:
        issues.append("没有可用的本期明细")
    if active.keys() & cancelled:
        issues.append("同一订单同时为取消及有效，请先核对状态")
    if any(len(days) != 1 for days in daysets.values()):
        issues.append("同一门店营业天数不一致，请先核对原始数据")
    if issues:
        return [], facts, issues, read
    tally: dict[str, int] = {}
    for store in active.values():
        tally[store] = tally.get(store, 0) + 1
    rows = [StoreRow(name=k, orders=v, days=next(iter(daysets[k]))) for k, v in tally.items()]
    order_key = {
        "orders": lambda r: (-r.orders, r.name),
        "days": lambda r: (-r.days, -r.orders, r.name),
        "store": lambda r: (r.name,),
    }
    return sorted(rows, key=order_key[sort]), facts, [], read
