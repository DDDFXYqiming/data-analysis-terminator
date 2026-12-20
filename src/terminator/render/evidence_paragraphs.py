"""Deterministic report paragraphs from one explicitly bound result set."""
from __future__ import annotations

from collections import Counter, defaultdict
from dataclasses import dataclass
from decimal import Decimal
from html import escape
from math import isfinite
import re
from typing import Any

from terminator.config.fact_references import FINDING_FIELDS, parts
from terminator.render.finding_references import resolve_fact_fields
from terminator.render.table_rows import path_value, row_predicate

TYPE = "evidence_paragraphs"
PROOF_KEYS = ("rows", "title", "object_keys", "group_key", "rank_by", "direction", "top",
              "include_ties", "selection", "paragraph_text", "zero_text", "lead_text", "tail_text",
              "missing_text", "empty_text", "filtered_text", "unusable_text", "when_missing", "when_empty")
_MAX_PARAGRAPHS = 40
_MAX_ROWS = 100_000
_PATH = re.compile(r"[A-Za-z][\w-]*(?:\.[A-Za-z][\w-]*){0,5}", re.ASCII)
_FORBIDDEN = re.compile(r"[\x00-\x1f\ue041\ue042]")
_UNBOUND = re.compile(r"\{[^}]*\}|\}")
_LITERAL_MARKUP = re.compile(r"([\\`*_\[\]~#])")
_ABSENT = object()

_BRANCHES = {
    "missing": ("missing_text", "本期未取得指定行集，不输出对象结论。"),
    "empty": ("empty_text", "本期指定行集明确没有数据行。"),
    "filtered": ("filtered_text", "本期可核对数据未命中所设筛选。"),
    "unusable": ("unusable_text", "本期没有可可靠比较的数据行，未输出排名结论。"),
    "limited": ("missing_text", "源结果声明为截断、近似或不完整，未输出排名结论。"),
}


@dataclass(frozen=True)
class Paragraph:
    slot: str
    source: str
    data: dict[str, Any]


@dataclass(frozen=True)
class Result:
    state: str
    paragraphs: tuple[Paragraph, ...] = ()
    notes: tuple[str, ...] = ()
    fallback: str = ""
    block: bool = False


def _path(value, name, *, optional=False):
    if optional and value in ("", None):
        return ""
    if not isinstance(value, str) or not _PATH.fullmatch(value) or len(value) > 100:
        raise ValueError(f"{name}必须填写公开字段路径")
    return value


def _single_line(value, label, scope):
    if value in (None, ""):
        return ""
    if not isinstance(value, str) or len(value) > 800 or _FORBIDDEN.search(value):
        raise ValueError(f"{label}只能是单段文字，最多 800 字")
    if scope:
        for match in FINDING_FIELDS.finditer(value):
            metric, key, _ = parts(match)
            head, dot, field = key.partition(".")
            if metric or not dot or head not in scope or not _PATH.fullmatch(field) or any(
                    k in {"text", "prompt", "reason", "raw", "content", "example"} for k in field.split(".")):
                raise ValueError(f"{label}使用了未公开的字段；只能使用 {scope} 内的明确绑定")
        leftovers = FINDING_FIELDS.sub("", value)
    else:
        leftovers = value
    if _UNBOUND.search(leftovers) or "{" in leftovers or re.search(r"\b(?:见下表|见下图)\b", leftovers) or any(
            word in leftovers for word in ("见下表", "见下图", "[图表]", "[表注]", "[表续]", "[并排")):
        raise ValueError(f"{label}不能含未知占位或不稳定的图表提示")
    return value.strip()


def validate(block):
    _path(block.get("rows"), "结果行集")
    _path(block.get("rank_by"), "排序量")
    _path(block.get("group_key"), "分组字段", optional=True)
    ids = block.get("object_keys")
    if not isinstance(ids, list) or not 1 <= len(ids) <= 4 or len(set(x for x in ids if isinstance(x,str))) != len(ids):
        raise ValueError("请填写 1 至 4 个不同的稳定对象键")
    for key in ids:
        _path(key, "稳定对象键")
    if block.get("direction", "desc") not in ("asc", "desc"):
        raise ValueError("排序仅支持从高到低或从低到高")
    top = block.get("top", 3)
    if type(top) is not int or not 1 <= top <= 20 or type(block.get("include_ties", True)) is not bool:
        raise ValueError("前 N 须为 1 至 20 的整数，并列选项须为是或否")
    for key in ("when_missing", "when_empty"):
        if block.get(key, "explain") not in ("explain", "hide", "block"):
            raise ValueError("缺项处理只能选说明、隐藏或阻断")
    for key in ("title", "missing_text", "empty_text", "filtered_text", "unusable_text"):
        _single_line(block.get(key), key, ())
    if not _single_line(block.get("paragraph_text"), "逐项段文字", ("row", "layout", "source")):
        raise ValueError("填写逐项段文字，例如：{row.名称字段}排第{layout.rank}")
    _single_line(block.get("zero_text"), "零值段", ("row", "layout", "source"))
    for key in ("lead_text", "tail_text"):
        _single_line(block.get(key), key, ("layout", "source"))
    if "selection" in block:
        rule = block["selection"]
        if not isinstance(rule, dict):
            raise ValueError("筛选条件须包含字段、关系和值")
        _path(rule.get("key"), "筛选字段")
        row_predicate(rule)
    if block.get("ledger_only"):
        raise ValueError("逐项说明是正文段落，不能作为 Excel 工作表")
    return block


def validate_sections(render):
    def visit(blocks):
        for block in blocks:
            if not isinstance(block,dict):
                continue
            if block.get("type") == TYPE:
                validate(block)
            elif block.get("type") == "row":
                visit(block.get("blocks") or [])
    for sid, section in ((render.get("content_templates") or {}).get("sections") or {}).items():
        if isinstance(section, dict):
            try:
                visit(section.get("blocks") or ())
            except ValueError as exc:
                raise ValueError(f"小节「{sid}」的逐项说明：{exc}") from exc


def _numeric(value):
    if type(value) in (int, float) and (type(value) is int or isfinite(value)):
        return Decimal(str(value))
    return None


def _key(value):
    if isinstance(value,str) and value.strip():
        return (0,value)
    if type(value) is int:
        return (1,value)
    return None


def _branch(block, state, notes=()):
    slot, default = _BRANCHES[state]
    mode = block.get("when_empty" if state in ("empty", "filtered") else "when_missing", "explain")
    return Result(state, notes=tuple(notes), fallback=(block.get(slot) or default).strip() if mode != "hide" else "",
                  block=mode == "block")


def evaluate(block, data, *, fetched=True):
    if not fetched:
        return Result("pending", fallback="保存配置并取真实数据后预览逐项段落。")
    try:
        validate(block)
    except ValueError as exc:
        return Result("invalid", fallback=str(exc), block=True)
    if not data or data.get("_error") or data.get("status") in ("missing_source", "unavailable", "failed", "error"):
        return _branch(block, "missing")
    source = block["rows"]
    rows = path_value(data,source,_ABSENT)
    if rows is _ABSENT or rows is None:
        return _branch(block,"missing",(f"未取得行集 {source}；不推断为空。",))
    coverage = data.get("rowset_coverage")
    if (data.get("complete") is False or data.get("approximate") is True or data.get("truncated") is True
            or data.get("status") in ("incomplete", "partial")
            or isinstance(coverage,dict) and coverage.get(source)=="limited"):
        return _branch(block,"limited")
    if not isinstance(rows,list) or len(rows)>_MAX_ROWS:
        return _branch(block,"unusable",("行集不是有效列表或超过安全处理上限。",))
    if not rows:
        return _branch(block,"empty")
    notices=[]
    if data.get("complete") is not True:
        notices.append("仅按此指标当前返回行编排，未能证实源覆盖业务全量。")
    keys=block["object_keys"]
    group_name=block.get("group_key")
    ordering=block["rank_by"]
    where=block.get("selection")
    match=row_predicate(where) if where else None
    candidates=[]
    keys_seen=Counter()
    problems=[]
    known_filtered=0
    num_eligible=0
    for i,row in enumerate(rows,1):
        if not isinstance(row,dict):
            problems.append((i,"不是可读记录"));continue
        if where:
            cell=path_value(row,where["key"],_ABSENT)
            valid=isinstance(cell,str) if where["op"]=="contains" else _numeric(cell) is not None
            if not valid:
                problems.append((i,f"筛选字段 {where['key']} 缺失或类型无效"));continue
            if not match(row):
                known_filtered+=1;continue
        num_eligible+=1
        key=tuple(_key(path_value(row,name)) for name in keys)
        group=_key(path_value(row,group_name)) if group_name else (0,"")
        value=_numeric(path_value(row,ordering))
        if group is None or any(k is None for k in key):
            problems.append((i,"缺少有效的稳定对象键或分组键"));continue
        keys_seen[group,key]+=1
        if value is None:
            problems.append((i,f"排序量 {ordering} 缺失或不是数值"));continue
        candidates.append((group,key,value,row,i))
    groups=defaultdict(list)
    for g,k,v,row,i in candidates:
        if keys_seen[g,k]!=1:
            problems.append((i,"同一组内稳定对象键重复；这些行均不参与排序"));continue
        groups[g].append((k,v,row,i))
    if problems:
        details="；".join(f"源第 {index} 行：{why}" for index,why in sorted(problems)[:6])
        notices.append(f"{len(problems)} 行未参与比较。{details}"+("；其余请查原行集" if len(problems)>6 else ""))
    if not groups:
        return _branch(block,"filtered" if known_filtered==len(rows) else "unusable",notices)
    if problems and block.get("when_missing")=="block":
        return _branch(block,"unusable",notices)
    top=block.get("top",3)
    selected=[]
    for group,entries in sorted(groups.items()):
        entries.sort(key=lambda item:(item[1] if block.get("direction")=="asc" else -item[1],item[0]))
        rank=0;previous=None
        for i,(_,value,row,_) in enumerate(entries,1):
            if i==1 or value!=previous:
                rank=i
            if i>top and (not block.get("include_ties",True) or rank>top):
                break
            selected.append((rank,i,group[1],value,row))
            previous=value
            if len(selected)>_MAX_PARAGRAPHS:
                return _branch(block,"unusable",(*notices,"段落（含并列）超过 40 个；请缩小范围，不静默截断。"))
    counts={"returned":len(rows),"eligible":num_eligible,"ranked":sum(map(len,groups.values())),
            "shown":len(selected),"filtered_out":known_filtered}
    scalar_source={k:v for k,v in data.items() if isinstance(k,str) and not k.startswith("_") and type(v) in (int,float)}
    context={"layout":counts,"source":scalar_source}
    paragraphs=[]
    if block.get("lead_text"):
        paragraphs.append(Paragraph("evidence:lead",block["lead_text"].strip(),context))
    for idx,(rank,i,group,v,row) in enumerate(selected,1):
        template=(block.get("zero_text") if v==0 else None) or block["paragraph_text"]
        paragraphs.append(Paragraph(f"evidence:{idx}",template.strip(),
            {**context,"row":row,"layout":{**counts,"rank":rank,"position":i,"group":group}}))
    if block.get("tail_text"):
        paragraphs.append(Paragraph("evidence:tail",block["tail_text"].strip(),context))
    return Result("ready",tuple(paragraphs),tuple(notices))


def _safe(value):
    value=_FORBIDDEN.sub(" ",str(value))
    value=_LITERAL_MARKUP.sub(r"\\\1",escape(value,quote=False))
    return re.sub(r"^(?:([-+])(?=\s)|([0-9]+)([.)])(?=\s))",
                  lambda m: "\\"+m[1] if m[1] else m[2]+"\\"+m[3],value)


def paragraph_copy(paragraph, metric, display=None, bind_field=None, *, published=False):
    result=resolve_fact_fields(paragraph.source,FINDING_FIELDS,None,default_metric=metric,default_data=paragraph.data,
        display=display, bind_field=bind_field, render_literals=_safe if published else None,
        render_value=(lambda _key,value:_safe(value)) if published else None)
    if result["issues"]:
        return {"text":"该段有字段未取得或类型不符，未输出对象结论。","issues":result["issues"]}
    return result


def preview(block,data,*,fetched,display=None):
    work=evaluate(block,data,fetched=fetched)
    return {"state":work.state,"fallback":work.fallback,"notes":work.notes,
            "signature":[block.get(k) for k in PROOF_KEYS],
            "paragraphs":[paragraph_copy(p,str(block.get("metric") or ""),display)["text"] for p in work.paragraphs]}


def render(block,data,section,position,numbering,display):
    from terminator.render.prose_anchors import binder
    from terminator.report_findings import note_check

    metric=str(block.get("metric") or "")
    work=evaluate(block,data)
    name=str(block.get("title") or "逐项说明")
    if work.block:
        raise ValueError(f"{getattr(section,'title','')}/{position}「{name}」：{work.fallback}")
    if not work.paragraphs and not work.fallback:
        return []
    lines=[]
    if work.paragraphs and block.get("title"):
        lines.extend([f"**{_safe(block['title'])}**",""])
    for p in work.paragraphs:
        result=paragraph_copy(p,metric,display,binder(section,position,p.slot,numbering),published=True)
        lines.extend([result["text"],""])
        if not getattr(numbering,"collect_only",False):
            for issue in result["issues"]:
                note_check(section,f"{position} · {name}",metric,kind=issue["kind"],
                    reference=p.slot+" · "+issue["ref"],reason=issue["reason"])
    if work.fallback:
        lines.extend([_safe(work.fallback),""])
    if work.notes and (work.paragraphs or work.fallback):
        lines.extend([_safe(" ".join(work.notes)),""])
    return lines
