"""Period-labelled operational evidence, kept separate from raw order calculations."""
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path
import re
from typing import Literal
from zipfile import BadZipFile
import csv

from pydantic import BaseModel

from terminator.report_materials import inspect_material, months

LABELS = {"response": "首次响应时限", "callback": "回访满意度"}
ATTACH_HEADERS = {
    "response": {"首次响应时限(分钟)", "首次响应时限"},
    "callback": {"回访满意度(%)", "回访满意度"},
}
COUNT_HEADERS = {
    "response": ("首次响应达标单数", "首次响应适用单数"),
    "callback": ("满意回访数", "有效回访数"),
}
SOURCE_PATTERNS = {
    "response": re.compile(r"(?:首次响应|首响)时限\s*(?:[:：]|为|是)?\s*(\d{1,4})\s*分钟"),
    "callback": re.compile(r"回访满意度\s*(?:[:：]|为|是)?\s*(\d{1,3}(?:\.\d{1,4})?)\s*[%％]"),
}
UNITS = {"response":"分钟", "callback":"%"}


class PeriodFact(BaseModel):
    status: Literal["recorded","missing","conflict"] = "missing"
    value: str = ""
    source: str = ""
    kind: Literal["archive","attachment",""] = ""
    numerator: int | None = None
    denominator: int | None = None
    count_source: str = ""


class PeriodFacts(BaseModel):
    response: PeriodFact
    callback: PeriodFact
    attachment: str = ""


def value_string(key: str, raw: str, explicit_units=True) -> str:
    v = raw.strip()
    if not v:
        return ""
    unit = UNITS[key]
    if v.endswith((unit,"％")) and (v[-1]!="％" or key=="callback"):
        v = v[:-len(unit)].strip()
    elif not explicit_units:
        raise ValueError(f"{LABELS[key]}请附{unit}，或在表头明确单位")
    pattern = r"\d{1,4}" if key=="response" else r"\d{1,3}(?:\.\d{1,4})?"
    if not re.fullmatch(pattern,v):
        raise ValueError(f"{LABELS[key]}的格式不正确")
    n = Decimal(v)
    if (key=="response" and not 0<n<=1440) or (key=="callback" and not 0<=n<=100):
        raise ValueError(f"{LABELS[key]}超出了有效范围")
    return format(n.normalize(), "f")


def read_fact_attachment(name: str, raw: bytes, month: str) -> dict[str,str]:
    if Path(name).suffix.lower() not in {".csv",".xlsx"}:
        raise ValueError("口径表请选择 CSV 或 Excel")
    rows = []
    def capture(label, columns, row):
        if rows:
            raise ValueError("口径表只能有一个期间的一行汇总，不可将逐单记录当作期间口径")
        rows.append((label,tuple(h.replace("（","(").replace("）",")") for h in columns),row))
    try:
        inspect_material(name,raw,on_row=capture)
    except (UnicodeError,csv.Error,BadZipFile) as exc:
        raise ValueError("口径表无法读取，请检查 UTF-8 CSV 或 Excel 文件") from exc
    if not rows:
        raise ValueError("没有可读的期间口径")
    _, headers, row = rows[0]
    month_keys = [i for i,h in enumerate(headers) if h.casefold() in {"month","月份","统计月","期间"}]
    if len(month_keys)!=1 or row[month_keys[0]] not in (month,month+"-01"):
        raise ValueError("口径表月份与所选期间不同或不明确")
    output = {}
    for key in LABELS:
        matches = [i for i,h in enumerate(headers) if h in ATTACH_HEADERS[key]]
        if len(matches)>1:
            raise ValueError(f"{LABELS[key]}出现了多个列，无法确定口径")
        if matches:
            i=matches[0]
            found=value_string(key,row[i],"(" in headers[i])
            if found:
                output[key]=found
    for key, labels in COUNT_HEADERS.items():
        indexes=[[i for i,h in enumerate(headers) if h==label] for label in labels]
        if not any(indexes):
            continue
        if any(len(items)!=1 for items in indexes):
            raise ValueError(f"{LABELS[key]}的两列计数必须唯一且同时填写")
        raw=[row[items[0]].strip() for items in indexes]
        if not any(raw):
            continue
        if not all(re.fullmatch(r"\d{1,12}",value) for value in raw):
            raise ValueError(f"{LABELS[key]}的分子与分母须来自同月明细或汇总整数")
        n,d=map(int,raw)
        if not d or n>d:
            raise ValueError(f"{LABELS[key]}的分母须大于零且不小于分子")
        if key=="response" and key not in output:
            raise ValueError("首次响应计数必须同时注明两列所使用的本期响应时限")
        if key=="callback":
            derived=Decimal(n)*100/d
            if key in output:
                shown=Decimal(output[key])
                digits=Decimal(1).scaleb(shown.as_tuple().exponent)
                if derived.quantize(digits,rounding=ROUND_HALF_UP)!=shown:
                    raise ValueError("回访汇总比率与同表分子分母不一致")
            else:
                output[key]=format(derived.quantize(Decimal(".01"),rounding=ROUND_HALF_UP).normalize(),"f")
        output[key+"_numerator"],output[key+"_denominator"]=str(n),str(d)
    if not output:
        raise ValueError("未填可核对的首次响应时限或回访满意度")
    return output


def evidence_blocks(blocks: list[dict], month: str):
    static_level=0
    for block in blocks:
        level=block.get("level") or 0
        text=block.get("text","")
        if static_level and level and level<=static_level:
            static_level=0
        if level and "续做时的两期口径记录" in text:
            static_level=level
        if static_level or block.get("note") or block.get("image") or block.get("kind")=="代码示例":
            continue
        explicit=months(text)
        if explicit and explicit!=[month]:
            continue
        yield block


def period_values(blocks: list[dict], attachment: dict | None, month: str) -> PeriodFacts:
    found = {}
    for key, pattern in SOURCE_PATTERNS.items():
        candidates = {}
        for block in evidence_blocks(blocks,month):
            for match in pattern.findall(block.get("text","")):
                try:
                    value = value_string(key,match)
                except ValueError:
                    continue
                candidates.setdefault(value,("archive","原件记录 · "+block["position"]))
        if attachment and key in attachment["values"]:
            candidates.setdefault(attachment["values"][key],("attachment","期间口径表 · "+attachment["name"]))
        if len(candidates)>1:
            found[key]=PeriodFact(status="conflict")
        elif not candidates:
            found[key]=PeriodFact()
        else:
            value,(kind,source)=next(iter(candidates.items()))
            count={}
            values=attachment["values"] if attachment else {}
            if values.get(key)==value and key+"_numerator" in values and key+"_denominator" in values:
                count={"numerator":int(values[key+"_numerator"]),"denominator":int(values[key+"_denominator"]),
                       "count_source":"期间口径表 · "+attachment["name"]}
            found[key]=PeriodFact(status="recorded",value=value,kind=kind,source=source,**count)
    return PeriodFacts(**found,attachment=attachment["name"] if attachment else "")


def fact_lines(facts: dict[str,PeriodFacts]) -> list[str]:
    lines=[]
    for month,item in sorted(facts.items()):
        for key,label in LABELS.items():
            fact=getattr(item,key)
            if fact.status=="recorded":
                text=f"{fact.value}{UNITS[key]}（{fact.source}）"
            elif fact.status=="conflict":
                text="材料口径冲突，待核对，不作统计"
            else:
                text=("缺少回访依据，无法核实" if key=="callback" else "未找到对应时限依据，无法核实")
            lines.append(f"{month} {label}：{text}。")
    return lines
