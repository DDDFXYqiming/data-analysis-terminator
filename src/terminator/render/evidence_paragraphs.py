"""Deterministic report paragraphs from one explicitly bound result set."""
from __future__ import annotations

from collections import Counter, defaultdict
from dataclasses import dataclass
from decimal import Decimal
from hashlib import sha256
from html import escape
import json
from math import isfinite
import re
from typing import Any

from terminator.analysis.metrics.result_contract import composition_coverage
from terminator.config.fact_references import FINDING_FIELDS, parts
from terminator.render.cross_ledger_route import SHEET_REF
from terminator.render.finding_references import numbered_references, resolve_fact_fields
from terminator.render.table_rows import path_value, row_predicate

TYPE = "evidence_paragraphs"
PROOF_KEYS = ("rows", "title", "object_keys", "group_key", "rank_by", "direction", "top",
              "include_ties", "selection", "paragraph_text", "zero_text", "lead_text", "tail_text",
              "missing_text", "empty_text", "filtered_text", "unusable_text", "when_missing", "when_empty",
              "evidence_state_field", "evidence_ready_state", "prior_field", "base_field", "minimum_base",
              "phase_text", "phase_action", "model_fields", "model_direction_field", "model_scope_fields", "model_reviews",
              "aux_evidence_metric", "aux_evidence_keys", "aux_evidence_fields")
_MAX_PARAGRAPHS = 40
_MAX_ROWS = 100_000
_PATH = re.compile(r"[A-Za-z][\w-]*(?:\.[A-Za-z][\w-]*){0,5}", re.ASCII)
_FORBIDDEN = re.compile(r"[\x00-\x1f\ue041\ue042]")
_UNBOUND = re.compile(r"\{[^}]*\}|\}")
_LITERAL_MARKUP = re.compile(r"([\\`*_\[\]~#])")
_ABSENT = object()
_REFERENCE_SLOTS = ("paragraph_text", "zero_text", "lead_text", "tail_text")
_HUMAN_FIELDS = frozenset({"meaning", "cause", "review", "owner", "advice", "priority", "baseline",
                           "indicator", "gap", "verify", "source_version"})
_PHASES = {
    "unconnected": "本对象的辅助依据未确认接入，不使用历史或人工结论。",
    "no_prior": "本对象缺少明确可比的前期依据，不计算变化。",
    "low_base": "本对象的有效分母过小或未知，不输出比率结论。",
}
_ID = re.compile(r"[0-9a-f]{64}", re.ASCII)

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
    subject: str = ""
    phase: str = "ready"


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


def _single_line(value, label, scope, *, number_refs=False):
    if value in (None, ""):
        return ""
    if not isinstance(value, str) or len(value) > 800 or _FORBIDDEN.search(value):
        raise ValueError(f"{label}只能是单段文字，最多 800 字")
    original = value
    if number_refs:
        from terminator.render.table_section import _REF_RE

        value = SHEET_REF.sub("", _REF_RE.sub("", value))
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
    return original.strip()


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
    if not _single_line(block.get("paragraph_text"), "逐项段文字", ("row", "layout", "source", "human"), number_refs=True):
        raise ValueError("填写逐项段文字，例如：{row.名称字段}排第{layout.rank}")
    _single_line(block.get("zero_text"), "零值段", ("row", "layout", "source", "human"), number_refs=True)
    for key in ("lead_text", "tail_text"):
        _single_line(block.get(key), key, ("layout", "source"), number_refs=True)
    if "selection" in block:
        rule = block["selection"]
        if not isinstance(rule, dict):
            raise ValueError("筛选条件须包含字段、关系和值")
        _path(rule.get("key"), "筛选字段")
        row_predicate(rule)
    for key in ("evidence_state_field", "prior_field", "base_field", "model_direction_field"):
        _path(block.get(key), key, optional=True)
    if block.get("evidence_state_field") and not _single_line(block.get("evidence_ready_state"), "已接入的明确状态", ()):
        raise ValueError("已选择依据状态字段时，也要填写可使用的确切状态")
    if block.get("base_field"):
        minimum = _numeric(block.get("minimum_base", 1))
        if minimum is None or minimum <= 0:
            raise ValueError("最低有效分母须大于零")
    for key in ("phase_text", "phase_action"):
        mapping = block.get(key) or {}
        if not isinstance(mapping, dict) or set(mapping) - _PHASES.keys():
            raise ValueError("逐项缺失分支配置无效")
        for value in mapping.values():
            if key == "phase_text":
                _single_line(value, "缺项段文字", ("row", "layout", "source"))
            elif value not in ("explain", "hide", "block"):
                raise ValueError("缺项分支仅支持说明、隐藏、阻断")
    for key in ("model_fields", "model_scope_fields"):
        fields = block.get(key) or []
        if not isinstance(fields, list) or len(fields) > 8 or len({x for x in fields if isinstance(x, str)}) != len(fields):
            raise ValueError("模型事实和版本字段最多各 8 个稳定字段")
        for field in fields:
            _path(field, key)
            if "." in field:
                raise ValueError("模型只读取公开的顶层标量字段")
    if block.get("model_direction_field") and block["model_direction_field"] not in (block.get("model_fields") or []):
        raise ValueError("模型方向必须来自已选择的、确定性算出的差额字段")
    if aux := block.get("aux_evidence_metric"):
        _path(aux, "人工依据指标")
        keys = block.get("aux_evidence_keys")
        fields = block.get("aux_evidence_fields")
        if not isinstance(keys, list) or len(keys) != 3 or len({k for k in keys if isinstance(k, str)}) != 3:
            raise ValueError("人工依据请分别映射本行的期间、类型和对象三个字段")
        for key in keys:
            _path(key, "人工依据业务键")
        if (not isinstance(fields, list) or not 1 <= len(fields) <= 6
                or not all(isinstance(k, str) and k in _HUMAN_FIELDS for k in fields)
                or len(set(fields)) != len(fields)):
            raise ValueError("人工依据只展示明确选择的已核定人工列")
    reviews = block.get("model_reviews") or {}
    if not isinstance(reviews, dict) or len(reviews) > _MAX_PARAGRAPHS:
        raise ValueError("本块的人工确认记录过多或格式无效")
    for subject, review in reviews.items():
        if (not isinstance(subject, str) or not _ID.fullmatch(subject) or not isinstance(review, dict)
                or set(review) != {"basis", "hypothesis"}
                or not isinstance(review["basis"], str) or not _ID.fullmatch(review["basis"])
                or not valid_hypothesis(review["hypothesis"])):
            raise ValueError("模型人工确认记录格式无效")
    if block.get("ledger_only") and block.get("delivery_mode") != "hidden":
        raise ValueError("逐项说明是正文段落，不能作为 Excel 工作表")
    return block


def validate_sections(render, metrics=None):
    definitions = {m.get("id"):m for m in (metrics or {}).get("metrics") or () if isinstance(m, dict)}

    def visit(blocks):
        for block in blocks:
            if not isinstance(block,dict):
                continue
            if block.get("type") == TYPE:
                validate(block)
                if metrics is not None and block.get("aux_evidence_metric"):
                    source = definitions.get(block["aux_evidence_metric"], {})
                    if source.get("module") != "auxiliary_evidence" or source.get("evidence_mode") != "review":
                        raise ValueError("辅助文字只可选择本方案的人工研判指标，不能接任意行集")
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


def signature(value):
    return sha256(json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"),
                             allow_nan=False, default=str).encode()).hexdigest()


def valid_hypothesis(value):
    return (isinstance(value, str) and 0 < len(value.strip()) <= 280 and not _FORBIDDEN.search(value)
            and not re.search(r"[{}<>]", value) and not re.search(r"[\[\]]", value))


def _confirmed_context(block, auxiliary):
    if not block.get("aux_evidence_metric") or not isinstance(auxiliary, dict):
        return {}
    version = auxiliary.get("source_version")
    coverage = auxiliary.get("rowset_coverage") or {}
    rows = auxiliary.get("rows")
    if (type(version) is not int or version < 1 or auxiliary.get("_error") or auxiliary.get("status") != "ok"
            or coverage.get("rows") != "complete" or not isinstance(rows, list) or len(rows) > _MAX_ROWS):
        return {}
    matches = {}
    duplicate = set()
    for row in rows:
        if not isinstance(row, dict):
            continue
        key = tuple(row.get(k) for k in ("period", "kind", "ref"))
        if not all(isinstance(x, str) and x.strip() for x in key):
            continue
        if key in matches:
            duplicate.add(key)
        proof = row.get("fact_basis")
        valid = (row.get("locked") is True and row.get("evidence_state") == "已核定"
                 and row.get("source_version") == version and isinstance(proof, str) and bool(proof)
                 and row.get("evidence_ref") == proof)
        matches[key] = ({k: row.get(k) for k in block["aux_evidence_fields"]} if valid else None)
        if valid:
            matches[key]["_version"] = version
            matches[key]["_basis"] = proof
    return {k: v for k, v in matches.items() if k not in duplicate and v is not None}


def object_phase(block, row, human):
    if block.get("aux_evidence_metric") and not human:
        return "unconnected"
    if field := block.get("evidence_state_field"):
        if path_value(row, field, _ABSENT) != block.get("evidence_ready_state"):
            return "unconnected"
    if field := block.get("prior_field"):
        if _numeric(path_value(row, field)) is None:
            return "no_prior"
    if field := block.get("base_field"):
        base = _numeric(path_value(row, field))
        if base is None or base < _numeric(block.get("minimum_base", 1)):
            return "low_base"
    return "ready"


def model_basis(block, paragraph):
    if (not paragraph.subject or paragraph.phase != "ready" or not block.get("model_fields")
            or paragraph.data.get("_model_evidence_complete") is not True):
        return None
    row = paragraph.data["row"]
    facts = []
    for index, key in enumerate(block["model_fields"], 1):
        value = row.get(key)
        if _numeric(value) is None:
            return None
        facts.append({"id": f"F{index}", "field": key, "value": value})
    scopes = []
    for key in block.get("model_scope_fields") or ():
        value = row.get(key)
        if _numeric(value) is None and not (isinstance(value, str) and 0 < len(value.strip()) <= 160):
            return None
        scopes.append((key, value))
    direction = "unspecified"
    if field := block.get("model_direction_field"):
        value = _numeric(row[field])
        direction = "increase" if value > 0 else "decrease" if value < 0 else "steady"
    subject = paragraph.subject
    fingerprint = signature([subject, block.get("metric"), block["rows"], facts, scopes, direction,
                             paragraph.data["layout"], paragraph.data.get("human"), block.get("prior_field"), block.get("base_field"),
                             block.get("evidence_state_field"), block.get("evidence_ready_state"), block.get("minimum_base")])
    return {"subject": subject, "basis": fingerprint, "facts": facts, "direction": direction}


def _branch(block, state, notes=()):
    slot, default = _BRANCHES[state]
    mode = block.get("when_empty" if state in ("empty", "filtered") else "when_missing", "explain")
    return Result(state, notes=tuple(notes), fallback=(block.get(slot) or default).strip() if mode != "hide" else "",
                  block=mode == "block")


def evaluate(block, data, *, fetched=True, auxiliary=None):
    if not fetched:
        return Result("pending", fallback="保存配置并取真实数据后预览逐项段落。")
    try:
        validate(block)
    except ValueError as exc:
        return Result("invalid", fallback=str(exc), block=True)
    if not data or data.get("_error") or data.get("status") in ("missing_source", "unavailable", "failed", "error"):
        return _branch(block, "missing")
    if data.get("source_state") == "unconnected":
        return _branch(block, "missing", ("指定来源未接入；不推断历史为零。",))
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
        for i,(object_key,value,row,_) in enumerate(entries,1):
            if i==1 or value!=previous:
                rank=i
            if i>top and (not block.get("include_ties",True) or rank>top):
                break
            selected.append((rank,i,group[1],value,row,signature([group,object_key])))
            previous=value
            if len(selected)>_MAX_PARAGRAPHS:
                return _branch(block,"unusable",(*notices,"段落（含并列）超过 40 个；请缩小范围，不静默截断。"))
    counts={"returned":len(rows),"eligible":num_eligible,"ranked":sum(map(len,groups.values())),
            "filtered_out":known_filtered}
    scalar_source={k:v for k,v in data.items() if isinstance(k,str) and not k.startswith("_") and type(v) in (int,float)}
    human_context = _confirmed_context(block, auxiliary)
    visible = []
    for idx,(rank,i,group,v,row,subject) in enumerate(selected,1):
        scope = tuple(path_value(row,key) for key in block.get("aux_evidence_keys") or ())
        human = human_context.get(scope) if all(isinstance(key,str) for key in scope) else None
        phase = object_phase(block, row, human)
        if phase != "ready":
            choice = (block.get("phase_action") or {}).get(phase, "explain")
            if choice == "hide":
                continue
            if choice == "block":
                return Result(phase, notes=tuple(notices), fallback=f"第 {idx} 项：{_PHASES[phase]}", block=True)
            template = (block.get("phase_text") or {}).get(phase) or _PHASES[phase]
        else:
            template=(block.get("zero_text") if v==0 else None) or block["paragraph_text"]
        visible.append((idx, rank, i, group, row, subject, phase, template))
    if not visible:
        return Result("empty", notes=tuple(notices))
    counts["shown"] = len(visible)
    complete = composition_coverage(data, source) == "complete"
    if not complete and block.get("model_fields"):
        notices.append("该行集没有完整性证明，不能重试或展示已确认的模型假设；仍保留已返回的确定性段。")
    context = {"layout": counts, "source": scalar_source, "_model_evidence_complete": complete}
    paragraphs = []
    if block.get("lead_text"):
        paragraphs.append(Paragraph("evidence:lead", block["lead_text"].strip(), context))
    for idx, rank, i, group, row, subject, phase, template in visible:
        paragraphs.append(Paragraph(f"evidence:{idx}", template.strip(),
            {**context, "row": row, "human": human or {},
             "layout": {**counts, "rank": rank, "position": i, "group": group}}, subject, phase))
    if block.get("tail_text"):
        paragraphs.append(Paragraph("evidence:tail",block["tail_text"].strip(),context))
    return Result("ready",tuple(paragraphs),tuple(notices))


def _safe(value):
    value=_FORBIDDEN.sub(" ",str(value))
    value=_LITERAL_MARKUP.sub(r"\\\1",escape(value,quote=False))
    return re.sub(r"^(?:([-+])(?=\s)|([0-9]+)([.)])(?=\s))",
                  lambda m: "\\"+m[1] if m[1] else m[2]+"\\"+m[3],value)


def paragraph_copy(paragraph, metric, display=None, bind_field=None, *, published=False, numbering=None,
                   titles=None, numbering_enabled=False, sheets=None):
    issues = []

    def render_copy(copy):
        result = resolve_fact_fields(copy, FINDING_FIELDS, None, default_metric=metric, default_data=paragraph.data,
            display=display, bind_field=bind_field, render_literals=_safe if published else None,
            render_value=(lambda _key,value:_safe(value)) if published else None)
        issues.extend(result["issues"])
        return result["text"]

    def numbered(copy):
        refs = numbered_references(copy, numbering=numbering, preview_titles=titles,
                                   numbering_enabled=numbering_enabled, render_copy=render_copy)
        issues.extend(refs["issues"])
        return refs["text"]

    pieces = []
    cursor = 0
    for match in SHEET_REF.finditer(paragraph.source):
        pieces.append(numbered(paragraph.source[cursor:match.start()]))
        name = (sheets or {}).get(match[1])
        if name:
            label = "Excel 工作表「" + name + "」"
            pieces.append(_safe(label) if published else label)
        else:
            issues.append({"ref": "同次 Excel 成品", "reason": "被引用工作表已不再交付、无实际数据行或无法确定",
                           "kind": "invalid_reference"})
        cursor = match.end()
    pieces.append(numbered(paragraph.source[cursor:]))
    if issues:
        return {"text":"该段有字段未取得或引用不符，未输出对象结论。","issues":issues}
    return {"text": "".join(pieces), "issues": []}


def review_for(block, paragraph):
    basis = model_basis(block, paragraph)
    if not basis:
        return None, None
    approved = (block.get("model_reviews") or {}).get(basis["subject"], {})
    return basis, approved.get("hypothesis") if approved.get("basis") == basis["basis"] else None


def preview(block,data,*,fetched,display=None,titles=None,numbering_enabled=False,auxiliary=None,sheets=None):
    work=evaluate(block,data,fetched=fetched,auxiliary=auxiliary)
    rows=[]
    paragraphs=[]
    for p in work.paragraphs:
        rendered=paragraph_copy(p,str(block.get("metric") or ""),display,titles=titles,numbering_enabled=numbering_enabled,sheets=sheets)
        basis, approved = review_for(block,p) if not rendered["issues"] else (None,None)
        paragraphs.append(rendered["text"]+("｜人工确认的模型假设："+approved if approved else ""))
        if basis:
            rows.append({"subject":basis["subject"],"basis":basis["basis"],"slot":p.slot,
                         "confirmed":bool(approved),"text":rendered["text"]})
    return {"state":work.state,"fallback":work.fallback,"notes":work.notes,
            "signature":[block.get(k) for k in PROOF_KEYS],"paragraphs":paragraphs,"modelCandidates":rows}


def render(block,data,section,position,numbering,display,auxiliary=None,sheets=None):
    from terminator.render.prose_anchors import binder
    from terminator.report_findings import note_check

    metric=str(block.get("metric") or "")
    work=evaluate(block,data,auxiliary=auxiliary)
    name=str(block.get("title") or "逐项说明")
    if work.block:
        raise ValueError(f"{getattr(section,'title','')}/{position}「{name}」：{work.fallback}")
    if not work.paragraphs and not work.fallback:
        return []
    lines=[]
    if work.paragraphs and block.get("title"):
        lines.extend([f"**{_safe(block['title'])}**",""])
    for p in work.paragraphs:
        result=paragraph_copy(p,metric,display,binder(section,position,p.slot,numbering),published=True,numbering=numbering,sheets=sheets)
        basis, approved = review_for(block,p) if not result["issues"] else (None,None)
        text=result["text"]
        if approved:
            text+="｜人工确认的模型假设："+_safe(approved)
        lines.extend([text,""])
        if basis and not approved and not getattr(numbering,"collect_only",False):
            note_check(section,f"{position} · {name}",metric,kind="manual_review",reference=p.slot,category="model",
                       reason="模型解释尚未确认，或所选事实和版本已变化；只输出确定性统计。")
        if not getattr(numbering,"collect_only",False):
            for issue in result["issues"]:
                note_check(section,f"{position} · {name}",metric,kind=issue["kind"],
                    reference=p.slot+" · "+issue["ref"],reason=issue["reason"])
    if work.fallback:
        lines.extend([_safe(work.fallback),""])
    if work.notes and (work.paragraphs or work.fallback):
        lines.extend([_safe(" ".join(work.notes)),""])
    return lines
