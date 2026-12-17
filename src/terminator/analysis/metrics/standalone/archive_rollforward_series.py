"""A confirmed historical point alongside exact live months, only in its own handoff."""
from __future__ import annotations

import calendar
import hashlib
import re
from decimal import Decimal
from pathlib import Path

from terminator.analysis.metrics.standalone.contributions import ratio
from terminator.data.query_scope import query_context
from terminator.data.source import local

SOURCE = "history_order_conversion"
METRIC = "archive_rollforward_series"
_ANCHOR = "history_verified_trend"
_FIELDS = ("module","conversion_object_field","conversion_month_field","conversion_group_field","scope",
           "base_field","base_op","base_value","conversion_field","conversion_op","conversion_value")


def _month(value):
    return isinstance(value,str) and re.fullmatch(r"20\d\d-(?:0[1-9]|1[0-2])",value) is not None


def _counts(base,converted):
    return type(base) is int and type(converted) is int and 0<=converted<=base and 0<base


def shape(metric):
    return {key:metric.get(key) for key in _FIELDS}


def handoff_anchor(data,source,comparison):
    return {_ANCHOR:{"origin":data.get("history_origin"),"row_filters":data.get("row_filters") or [],
                     "definition":shape(source),**comparison}}


def _whole_scope(context,data,month):
    if data.get("target_month") or not _month(month):
        return False
    query=context.get("query")
    if not context.get("start_date") and not context.get("end_date"):
        return query in (None,{"match_all":{}})
    y,m=map(int,month.split("-"))
    start,end=f"{month}-01",f"{month}-{calendar.monthrange(y,m)[1]:02d}"
    return (
        str(context.get("start_date"))[:10]==start and
        str(context.get("end_date"))[:10]==end and
        query in (None,query_context(start,end,data,"")["query"])
    )


def _trusted(context):
    data=context.get("data_profile") or {}
    anchor=data.get(_ANCHOR)
    origin=data.get("history_origin")
    path=context.get("profile_path")
    if not isinstance(anchor,dict) or not isinstance(origin,str) or not re.fullmatch(r"[a-f0-9]{32}",origin):
        return None,"未找到本方案已确认的归档交接对照"
    if anchor.get("origin")!=origin or not path or Path(path).name!="history_"+hashlib.sha256(origin.encode()).hexdigest()[:16]:
        return None,"历史对照不属于当前正式方案"
    if not local(data) or anchor.get("row_filters")!=(data.get("row_filters") or []) or not _whole_scope(context,data,anchor.get("current_month")):
        return None,"本次范围或日期不是交接时的完整本期，未拼接历史点"
    before,current=anchor.get("prior_month"),anchor.get("current_month")
    if not _month(before) or before>=current or not _counts(anchor.get("base"),anchor.get("converted")):
        return None,"已保存的历史期间或分子分母无效"
    # Validate the exact metric that the generated profile uses, including original predicates.
    from terminator.config.profile import ProfileError, load_profile
    try:
        items=load_profile(str(path))["metrics"]["metrics"]
        bound=next(item for item in items if item.get("id")==SOURCE)
    except (OSError, ValueError, StopIteration, KeyError, TypeError, ProfileError):
        return None,"未能核对正式当前指标口径，不拼接历史点"
    if bound.get("module")!="object_conversion" or not bound.get("conversion_month_field") or shape(bound)!=anchor.get("definition"):
        return None,"本期指标口径已变，旧对照不自动套用"
    return anchor,""


class Module:
    module=METRIC

    def build_query(self,definition,context):
        return None

    def normalize(self,definition,response,context):
        src=(context.get("metric_inputs") or {}).get("source") or {}
        if definition.inputs!={"source":SOURCE} or src.get("status")!="ok" or not src.get("scopeSeries") or src.get("_error"):
            return {"groupRows":[],"status":"incomplete","history_note":"本期来源未完成，未引用历史对照。"}
        rows={}
        for row in src.get("groupRows",[]):
            if not isinstance(row,dict) or not _month(row.get("group")):
                continue
            month=row["group"]
            if month in rows and rows[month] != row:
                return {"groupRows":[],"status":"incomplete","history_note":"本期出现同月冲突结果，请先核对。"}
            rows[month]=dict(row)
        anchor,reason=_trusted(context)
        if anchor:
            live=rows.get(anchor["current_month"],{})
            if not _counts(live.get("base"),live.get("converted")):
                reason="缺少交接目标月的已核本期结果，未引用历史对照"
            elif anchor["prior_month"] in rows and _counts(rows[anchor["prior_month"]].get("base"),rows[anchor["prior_month"]].get("converted")):
                reason="当前数据已有同月实际点，保留实际结果，不叠加历史点"
            else:
                base,converted=anchor["base"],anchor["converted"]
                # Never replace an actual point; a missing placeholder is not an observation.
                rows[anchor["prior_month"]]={
                    "group":anchor["prior_month"],"scopeType":"组内","base":base,"converted":converted,
                    "pct":ratio(Decimal(converted),Decimal(base)),"state":"上期已确认对照",
                }
                reason=f'上期对照：{anchor["prior_month"]} 投诉率 {rows[anchor["prior_month"]]["pct"]:.2f}%（同范围已确认试算）；本期按实际数据重算'
        return {"groupRows":[rows[key] for key in sorted(rows)],"status":"ok","history_note":reason+"。"}
