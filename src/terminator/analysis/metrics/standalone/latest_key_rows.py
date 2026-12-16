"""Read-only earliest/latest row selection against a fixed, scoped local snapshot."""
from __future__ import annotations

from collections import defaultdict
from decimal import Decimal, localcontext

from terminator.analysis.metrics.standalone.contributions import docs
from terminator.analysis.portable.definition import DATES, NUMERIC
from terminator.data.link_sources import decimal_value, key_label, key_of, keys, primary_query, scalar, snapshot_rows

_MAX_SAMPLE = 100
_LABELS = {
    "beforeRows": "可见原始行数", "keptRows": "保留行数", "excludedRows": "排除行数",
    "beforeAmount": "原始金额", "keptAmount": "保留金额", "excludedAmount": "排除金额",
    "emptyKeyRows": "空键行数", "ambiguousGroups": "需补排序规则的键组",
    "key": "业务键", "reason": "需要核对", "affected": "影响行数", "positions": "源行序号（样例）",
}


def choose(records, key_cols, time_col, tiebreaker, amount_col, mode, limit, version):
    groups = defaultdict(list)
    keep = []
    empty = 0

    def money(rows):
        amounts = [v for _, row in rows if (v := decimal_value(row.get(amount_col))) is not None]
        return sum(amounts, Decimal(0)) if amounts else None

    for pos, row in records:
        if mode == "keep_all":
            keep.append((pos, row))
            continue
        k = key_of(row, key_cols)
        if k is None:
            empty += 1
            keep.append((pos, row))
        else:
            groups[k].append((pos, row))
    excluded = []
    issues = []
    def decide(k, candidates):
        if len(candidates) == 1:
            return candidates[0], None
        time_values = [row.get(time_col) for _, row in candidates]
        if any(value is None for value in time_values):
            return None, "候选记录缺业务时间"
        best = (max if mode == "latest" else min)(time_values)
        tied = [item for item in candidates if item[1][time_col] == best]
        if len(tied) == 1:
            return tied[0], None
        if not tiebreaker:
            return None, "业务时间并列，未设第二排序键"
        versions = [row.get(tiebreaker) for _, row in tied]
        if any(value is None or isinstance(value, str) and not value.strip() for value in versions):
            return None, "并列行缺第二排序值"
        latest_version = max(versions)
        ranked = [item for item in tied if item[1][tiebreaker] == latest_version]
        return (ranked[0], None) if len(ranked) == 1 else (None, "第二排序值仍并列")

    for k, candidates in groups.items():
        chosen, reason = decide(k, candidates)
        if chosen is None:
            keep.extend(candidates)
            issues.append(dict(key=key_label(k), reason=reason, affected=len(candidates),
                               positions="、".join(str(pos) for pos, _ in candidates[:4])))
            continue
        keep.append(chosen)
        excluded.extend(item for item in candidates if item[0] != chosen[0])

    with localcontext() as context:
        context.prec = 50
        a, b = money(keep), money(excluded)
        before = None if a is None and b is None else (a or Decimal(0)) + (b or Decimal(0))
    audit = issues[:_MAX_SAMPLE]
    kept = sorted(keep, key=lambda item: item[0])
    values = dict(beforeRows=len(keep)+len(excluded), keptRows=len(keep), excludedRows=len(excluded),
                  beforeAmount=scalar(before), keptAmount=scalar(a), excludedAmount=scalar(b),
                  emptyKeyRows=empty if mode != "keep_all" else None, ambiguousGroups=len(issues))
    mode_name = {"keep_all":"关闭选择", "latest":"保留最新", "earliest":"保留最早"}[mode]
    scope = (f"本地主表 v{version} · {mode_name}。当前可见明细原始 {values['beforeRows']} 行、"
             f"保留 {len(keep)} 行、排除 {len(excluded)} 行；"
             "分析不改源表，导入前已被覆盖的旧记录不在此范围。")
    if before is not None:
        scope += f" 原始金额 {format(before,'f')}，保留金额 {format(a,'f') if a is not None else '无'}。"
    if issues:
        scope += f" {len(issues)} 个业务键尚无稳定次序，先保留全组，不任取一行。"
    if empty:
        scope += f" {empty} 行空键分别保留，不合为一组。"
    return dict(scopeSeries=True, labels=_LABELS, scope=scope, status="ok",
                summaryRows=[values], auditRows=audit, **values,
                rows=[{k:scalar(value) for k,value in row.items()} for _,row in kept[:limit]],
                truncatedRowSets=(["rows"] if len(kept)>limit else [])+(["auditRows"] if len(issues)>len(audit) else []))


class LatestKeyRows:
    module = "latest_key_rows"
    DIRECT_LOCAL_ACCESS = True
    PARAM_SCHEMA = {
        "revision_keys": docs("array", "候选业务键（可多列）", itemType="string"),
        "revision_time": docs("string", "业务时间列", fieldType="datetime"),
        "revision_version": docs("string", "同时间时取最大版本号（可选）", fieldType="numeric"),
        "revision_mode": docs("enum", "保留逻辑", default="latest", options=["latest", "earliest", "keep_all"]),
        "revision_amount": docs("string", "用于核对金额的数值列", fieldType="numeric"),
        "revision_limit": docs("integer", "仅限制保留明细的展示条数", default=200),
    }
    PARAM_KEYS = tuple(PARAM_SCHEMA)

    def build_query(self, definition, context):
        return None

    def normalize(self, definition, response, context):
        p = definition.params
        snap = context.get("snapshot")
        if snap is None:
            return dict(status="missing_source", scopeSeries=True, scope="请先导入主表明细", rows=[])
        mode = p.get("revision_mode","latest")
        if mode not in {"latest","earliest","keep_all"}:
            raise ValueError("请选择保留最新、保留最早或关闭")
        query = primary_query(context)
        key_cols = keys(p.get("revision_keys")) if mode != "keep_all" else []
        time_col = p.get("revision_time")
        version_col = p.get("revision_version")
        amount_col = p.get("revision_amount")
        if mode != "keep_all":
            if time_col in key_cols or time_col not in query.types or query.types[time_col] not in DATES:
                raise ValueError("业务时间须为当前方案中独立于业务键的日期或日期时间字段")
            if any(k not in query.types for k in key_cols):
                raise ValueError("有候选键不在当前方案声明中")
            if version_col and (version_col in key_cols or query.types.get(version_col) not in NUMERIC):
                raise ValueError("第二排序键须为独立的当前方案数值字段")
        if amount_col and query.types.get(amount_col) not in NUMERIC:
            raise ValueError("金额须为当前方案可见的数值字段")
        limit = p.get("revision_limit",200)
        if type(limit) is not int or not 1 <= limit <= 1000:
            raise ValueError("明细只能选 1 至 1000 行，汇总不受展示条数影响")
        visible = [k for k in snap.schema if k in query.types]
        return choose(snapshot_rows(snap, visible, query), key_cols, time_col, version_col,
                      amount_col, mode, limit, snap.version)
