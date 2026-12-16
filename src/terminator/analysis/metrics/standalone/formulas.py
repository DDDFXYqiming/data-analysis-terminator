"""Read-only scalar, weighted row and first-match calculations."""
from __future__ import annotations

from collections import defaultdict
from decimal import Decimal, localcontext

from terminator.analysis.metrics.standalone.contributions import decimal, docs, numeric
from terminator.analysis.portable import AnalysisSpec, Dimension, Measure
from terminator.analysis.portable.definition import NUMERIC
from terminator.analysis.portable.expression import (
    ExpressionError, RESERVED, compile_expression, evaluate, inferred, logical,
)


def bindings(raw,limit=8):
    if raw is None:
        return {}
    if not isinstance(raw,list) or len(raw)>limit:
        raise ValueError(f"最多绑定 {limit} 个引用")
    out={}
    for item in raw:
        if not isinstance(item,str) or "=" not in item:
            raise ValueError("引用需同时给出名称和来源")
        alias,value=(part.strip() for part in item.split("=",1))
        if not alias.isidentifier() or len(alias)>30 or alias in RESERVED|{"__proto__","prototype","constructor"} or alias in out:
            raise ValueError(f"引用名称「{alias}」无效、重复或是保留字")
        if not value or len(value)>255:
            raise ValueError(f"引用「{alias}」没有有效来源")
        out[alias]=value
    return out


def lookup(data,path):
    for key in path.split("."):
        if not isinstance(data,dict) or key not in data:
            return None
        data=data[key]
    return data


def check_formula_links(item, definitions):
    from terminator.analysis.metrics.result_contract import describe

    paths=bindings(item.get("formula_bindings"))
    refs=item.get("inputs") or {}
    if set(paths)!=set(refs):
        raise ValueError("每个公式引用都要绑定同名的已保存指标与数值路径")
    compile_expression(item.get("formula_expression"), paths)
    for symbol,path in paths.items():
        key=refs[symbol]
        if key==item.get("id") or key not in definitions:
            raise ValueError(f"公式引用「{symbol}」不能指向自身或不存在的指标")
        d=definitions[key]
        contract=describe(d["module"],d)
        spec=contract["scalars"].get(path)
        if not spec or spec["type"] not in {"integer","number"}:
            raise ValueError(f"引用「{symbol}」的路径 {path} 不是「{key}」声明的可用标量数值")


def label(title):
    return str(title).strip()[:40] if isinstance(title,str) and title.strip() else "计算值"


class MetricFormula:
    module="metric_formula"
    CONSTANT_EXPRESSION=True
    PARAM_SCHEMA={
        "formula_expression":docs("string","公式，可用括号、负号及四则运算",True),
        "formula_bindings":docs("array","已保存的标量数值引用",itemType="string"),
        "formula_percent":docs("boolean","用百分比显示但保留未格式化值",default=False),
        "formula_label":docs("string","结果列名"),
    }
    PARAM_KEYS=tuple(PARAM_SCHEMA)

    def build_query(self,definition,context):
        return None

    def normalize(self,definition,response,context):
        p=definition.params
        paths=bindings(p.get("formula_bindings"))
        refs=context.get("metric_inputs") or {}
        fn=compile_expression(p.get("formula_expression"),paths)
        result_label=label(p.get("formula_label"))
        out=dict(scopeSeries=True,labels={"expression":"公式","shown":result_label,"state":"状态"},
                 scope="按保存的指标 ID 和数值路径取值；单位不从上游自动继承。")
        reason=None
        vals={}
        for k,path in paths.items():
            data=refs.get(k) or {}
            if data.get("complete") is False or data.get("approximate") or data.get("_error"):
                reason=f"上游引用「{k}」未返回可用的精确值"
                break
            val=decimal(lookup(data,path))
            if val is None:
                reason=f"上游引用「{k}」的 {path} 缺值或不是数值"
                break
            vals[k]=val
        val=None
        if not reason:
            try:
                val=evaluate(fn,vals)
            except ExpressionError as exc:
                reason=str(exc)
        if p.get("formula_percent") and val is not None:
            shown=f"{val:.2%}"
        else:
            shown=numeric(val)
        return dict(out, value=numeric(val), shown=shown, reason=reason,
                    status="ok" if not reason else "undefined",
                    rows=[dict(expression=p["formula_expression"],shown=shown,state=reason or "可算")],
                    referenced=list(paths))


ROW_PARAMS={
    "formula_bindings":docs("array","按引用名绑定同一来源的字段",itemType="string"),
    "formula_label":docs("string","新列名称"),
    "formula_group_field":docs("string","可选：逐行计算后按此字段汇总"),
    "formula_row_field":docs("string","可选：用于核对每条原记录的稳定标识"),
}


class RowCalculation:
    EXACT_RESULT_VALUES=True
    ANALYSIS_NEEDS_CONTEXT=True

    def __init__(self,module):
        self.module=module
        self.PARAM_SCHEMA=dict(ROW_PARAMS)
        if module=="row_formula":
            self.PARAM_SCHEMA["formula_expression"]=docs("string","用同一行的字段编写四则公式",True)
        else:
            self.PARAM_SCHEMA.update(
                case_conditions=docs("array","逐条判定条件，首条命中即停止",True,itemType="string"),
                case_results=docs("array","命中后返回的表达式",True,itemType="string"),
                case_default=docs("string","未命中时返回的表达式",True),
                case_kind=docs("enum","结果类型",default="text",options=["text","number"]))
        self.PARAM_KEYS=tuple(self.PARAM_SCHEMA)

    def build_analysis(self,definition,context=None):
        if definition.inputs:
            raise ValueError("逐行计算只能读取同一份数据集，不能把不同来源按行配对")
        environment=context if context is not None else {}
        p=definition.params
        cfg=prepare(self.module,p,environment)
        return AnalysisSpec(dimensions=[Dimension(key=key,field=source) for source,key in cfg["fields"].items()],
                            measures=[Measure(key="records",op="count")])

    def build_query(self,definition,context):
        return None

    def normalize(self,definition,response,context):
        with localcontext() as ctx:
            ctx.prec=54
            return row_results(self.module,definition.params,response,context)


def prepare(mode,p,context):
    refs=bindings(p.get("formula_bindings"),4)
    types=context.get("data_profile",{}).get("field_types",{})
    fields={}
    kinds={}
    for alias,field in refs.items():
        kind=types.get(field)
        if kind not in NUMERIC|{"bool","boolean","string","keyword"}:
            raise ValueError(f"引用「{alias}」需要声明为数值、布尔或精确文本列")
        typ="number" if kind in NUMERIC else "bool" if kind in {"bool","boolean"} else "text"
        if mode=="row_formula" and typ!="number":
            raise ValueError(f"四则公式引用「{alias}」必须是数值列")
        kinds[alias]=typ
    group=p.get("formula_group_field"); identity=p.get("formula_row_field")
    for field in [*refs.values(),group,identity]:
        if field:
            fields.setdefault(field,f"p{len(fields)+1}")
    if mode=="row_formula":
        fn=compile_expression(p.get("formula_expression"),refs)
        return dict(refs=refs,fields=fields,kinds=kinds,fn=fn,group=group,identity=identity)
    conditions,outcomes=p.get("case_conditions"),p.get("case_results")
    if (not isinstance(conditions,list) or not isinstance(outcomes,list)
            or not 1<=len(conditions)==len(outcomes)<=12):
        raise ValueError("请配置 1–12 条有条件和返回值的规则，再填写兜底")
    kind=p.get("case_kind","text")
    if kind not in {"text","number"}:
        raise ValueError("规则结果只能选择文本或数值")
    def parse(source, expected):
        ast=compile_expression(source,refs,logic=True)
        if inferred(ast,kinds) not in {expected,"null"}:
            raise ValueError("条件必须返回真/假，返回值类型须与所选结果类型一致")
        return ast
    compiled=[]
    for i,(c,v) in enumerate(zip(conditions,outcomes,strict=True),1):
        try:
            compiled.append((parse(c,"bool"),parse(v,kind)))
        except ValueError as exc:
            raise ValueError(f"规则 {i}：{exc}") from exc
    try:
        default=parse(p.get("case_default"),kind)
    except ValueError as exc:
        raise ValueError(f"兜底规则：{exc}") from exc
    return dict(refs=refs,fields=fields,kinds=kinds,clauses=compiled,default=default,
                group=group,identity=identity)


def grouped_values(row_groups,conditional):
    if conditional:
        stats=defaultdict(lambda:[None,None,0])
        for row in row_groups:
            k=(type(row["group"]).__name__,str(row["group"]),type(row["value"]).__name__,str(row["value"]))
            e=stats[k]
            e[0],e[1],e[2]=row["group"],row["value"],e[2]+row["records"]
        return [dict(group=g,value=v,records=n) for _,(g,v,n) in sorted(stats.items())]
    stats=defaultdict(lambda:[None,Decimal(0),0,0])
    for row,raw in row_groups:
        key=(type(row["group"]).__name__,str(row["group"]))
        entry=stats[key]
        entry[0]=row["group"]
        entry[2]+=row["records"]
        if raw is not None:
            entry[1]+=raw*row["records"]
            entry[3]+=row["records"]
    return [dict(group=g,value=numeric(x) if n else None,records=k,valid=n,excluded=k-n)
            for _,(g,x,k,n) in sorted(stats.items())]


def row_results(mode,p,data,context):
    cfg=prepare(mode,p,context)
    conditional=mode=="case_calculation"
    title=label(p.get("formula_label"))
    base=dict(scopeSeries=True,labels=dict(key="原记录键",group="分组",value=title,records="原记录数",
                                          branch="命中规则",state="状态",valid="参与计算",excluded="未参与"))
    if data.get("complete") is not True or data.get("approximate") is not False:
        return dict(base,rows=[],groupRows=[],branchRows=[],status="incomplete",scope="来源不完整，不计算派生列")
    rows=[];groups=[];weighted=Decimal(0);valid=0;excluded=0
    if conditional:
        hits=[0]*(len(cfg["clauses"])+1)
    for fact in data.get("items",()):
        vals={}
        for alias,field in cfg["refs"].items():
            value=fact.get(cfg["fields"][field])
            vals[alias]=decimal(value) if cfg["kinds"][alias]=="number" else value
        n=fact["records"]
        value=None;branch="";problem=None
        try:
            if conditional:
                for i,(pred,result) in enumerate(cfg["clauses"],1):
                    if logical(evaluate(pred,vals),pred):
                        branch=f"规则 {i}"
                        hits[i-1]+=n
                        value=evaluate(result,vals)
                        break
                else:
                    branch="兜底";hits[-1]+=n
                    value=evaluate(cfg["default"],vals)
            else:
                value=evaluate(cfg["fn"],vals)
        except ExpressionError as exc:
            problem=str(exc)
        if value is None:
            excluded+=n
        else:
            valid+=n
            if isinstance(value,Decimal):
                weighted+=value*n
        out_value=numeric(value) if isinstance(value,Decimal) else value
        key=fact.get(cfg["fields"].get(cfg["identity"])) if cfg["identity"] else None
        group=fact.get(cfg["fields"].get(cfg["group"])) if cfg["group"] else "全部"
        shown={f"in{i}": numeric(v) if isinstance(v,Decimal) else v for i,v in enumerate(vals.values(),1)}
        for i,alias in enumerate(vals,1):
            base["labels"][f"in{i}"]=alias
        row=dict(key=key,group=group,**shown,value=out_value,records=n,state=problem or ("明确留空" if value is None else "可算"))
        if conditional:
            row["branch"]=branch or "条件不可算"
        rows.append(row)
        groups.append(row if conditional else (row,value))
    branches=[]
    if conditional:
        branches=[dict(branch=f"规则 {i}",expression=c,records=hits[i-1]) for i,c in enumerate(p["case_conditions"],1)]
        branches.append(dict(branch="兜底",expression="其余情况",records=hits[-1]))
    return dict(base,rows=rows,groupRows=grouped_values(groups,conditional),branchRows=branches,
                status="ok" if rows else "empty",
                scope=("按顺序匹配，仅计算命中的分支；空值不当成零。" if conditional
                       else "先用同一原记录的字段逐行计算，再按组汇总。空值或除零的记录保留，不计入汇总。"),
                total=numeric(weighted) if valid and not (conditional and p.get("case_kind","text")=="text") else None,
                valid=valid,excluded=excluded)
