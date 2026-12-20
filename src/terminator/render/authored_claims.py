"""Conservative human-review cues for assertions not supplied by bound fields."""
from __future__ import annotations

import re

_LITERAL_NUMBER = re.compile(r"(?<![A-Za-z0-9_.])[-+]?\d[\d,]*(?:\.\d+)?\s*(?:[%％]|个百分点|万条|万件|条|件|人次|人|小时|分钟)")
_COUNTING = re.compile(r"(?:已|按[^，。；\n]{0,22})去重|去重(?:后|数|统计)|不重复计数|(?:以|按)[^，。；\n]{1,30}(?:为分母|作为分母)")
_PERIOD = re.compile(r"(?:仅|只)(?:统计|计算|覆盖|包含)(?:本月|当月|单月|本期|当期|本季度|本年度)|"
                     r"全期累计|历史累计|截至\s*\d{4}(?:年|[-/])\s*\d{1,2}")
_RANK = re.compile(r"(?:排名|位列|列为)(?:第\s*[0-9一二三四五六七八九十百]+(?:\s*位)?|榜首|首位)")
_CAUSE = re.compile(r"(?:由|因)[^，。；！？\n]{1,24}(?:导致|造成|所致)|(?:原因(?:在于|是)|根因(?:在于|是))")


def manual_claims(source: str, fields: re.Pattern, *, scope: str) -> list[dict]:
    authored = fields.sub(" ", source)
    rules = [(_LITERAL_NUMBER, "固定数字", "固定数字未按当前指标核验；请以实际统计和报告期核对")]
    if scope in ("note", "finding", "overview"):
        position = "注释" if scope == "note" else "此处"
        rules.append((_COUNTING, "去重或分母口径", f"{position}声称去重或指定了分母；请与实际指标口径核对"))
    if scope in ("finding", "overview"):
        rules.extend((
            (_PERIOD, "统计期间", "文字指定的统计期间未随字段核验；请与实际取数范围核对"),
            (_RANK, "名次", "手写名次未按当前报告核验；请对照本节实际排名"),
            (_CAUSE, "因果断言", "原因说法不能由统计字段自动证实；请核实证据或标明为推测"),
        ))
    return [{"kind": "manual_review", "ref": ref, "reason": reason,
             "category": "fixed_number" if pattern is _LITERAL_NUMBER else "scope"}
            for pattern, ref, reason in rules if pattern.search(authored)]
