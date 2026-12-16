"""Exact two-axis pivot with semantic (not display-column) totals."""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field
from decimal import Decimal, localcontext
from hashlib import sha256
import json
import math

from terminator.analysis.portable import AnalysisSpec, Condition, Dimension, Measure
from terminator.analysis.metrics.standalone.contributions import decimal, docs, numeric, ratio

MAX_VISIBLE_COLUMNS = 80
MAX_VISIBLE_ROWS = 2_000
MAX_PIVOT_CELLS = 60_000

MEASURES = {"records": "笔数", "amount": "金额", "unique": "去重数", "rate": "转化率（%）"}


def identical_key(value):
    """A distinct null, empty, false, zero and string identity, not a concatenated label."""
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), default=str)


def value_order(value):
    if type(value) in (int, float) and math.isfinite(value):
        return 0, value
    if value is None:
        return 3, ""
    return (1, str(value)) if type(value) is bool else (2, str(value))


def display(value):
    if value is None:
        return "（空值）"
    if value == "":
        return "（空字符串）"
    if type(value) is bool:
        return "是" if value else "否"
    return str(value)


def pivot_fields(p):
    row, col = p.get("pivot_row_field"), p.get("pivot_column_field")
    if not row or not col or row == col:
        raise ValueError("请分别选择两个不同的行、列维度")
    picked = ["records"] if p.get("pivot_include_count", True) else []
    for key, measure in (("pivot_value_field","amount"),("pivot_distinct_field","unique"),("pivot_hit_field","rate")):
        if p.get(key):
            picked.append(measure)
    if not picked:
        raise ValueError("请至少选择一种度量")
    return row,col,picked


class Module:
    module = "pivot_matrix"
    EXACT_RESULT_VALUES = True
    PARAM_SCHEMA = {
        "pivot_row_field": docs("string","透视行字段",True),
        "pivot_column_field": docs("string","透视列字段",True),
        "pivot_row_grain": docs("enum","行维度是日期时可按日、周或月",options=["day","week","month"]),
        "pivot_column_grain": docs("enum","列维度是日期时可按日、周或月",options=["day","week","month"]),
        "pivot_include_count": docs("boolean","显示记录笔数",default=True),
        "pivot_value_field": docs("string","金额或其他可加的数值列",fieldType="numeric"),
        "pivot_distinct_field": docs("string","计算去重数时使用的稳定对象键",fieldType="not_datetime"),
        "pivot_hit_field": docs("string","转化率分子：值为真的布尔列",fieldType="boolean"),
        "pivot_eligible_field": docs("string","转化率分母：为真的布尔列；未选则为全部记录",fieldType="boolean"),
        "pivot_row_total": docs("boolean","显示各行在所有列上的小计",default=True),
        "pivot_column_total": docs("boolean","显示各列在所有行上的小计",default=True),
        "pivot_grand_total": docs("boolean","显示全体累计总计",default=True),
    }
    PARAM_KEYS = tuple(PARAM_SCHEMA)

    def build_analysis(self, definition):
        if definition.inputs:
            raise ValueError("透视汇总需要真实对象粒度，不能使用已汇总或已截断的结果")
        p = definition.params
        row,col,metrics=pivot_fields(p)
        required = [Dimension(key="axis_row", field=row, grain=p.get("pivot_row_grain")),
                    Dimension(key="axis_col", field=col, grain=p.get("pivot_column_grain"))]
        ops = [Measure(key="records", op="count")]
        if "amount" in metrics:
            ops.append(Measure(key="amount",op="sum",field=p["pivot_value_field"]))
        if "unique" in metrics:
            subject=p["pivot_distinct_field"]
            if subject not in {row,col} or subject==row and p.get("pivot_row_grain") or subject==col and p.get("pivot_column_grain"):
                required.append(Dimension(key="subject",field=subject))
        if "rate" in metrics:
            eligible = p.get("pivot_eligible_field")
            base = [Condition(field=eligible,op="eq",value=True)] if eligible else []
            numerator = [*base, Condition(field=p["pivot_hit_field"],op="eq",value=True)]
            ops.extend([Measure(key="eligible",op="count",where=base or None),
                        Measure(key="converted",op="count",where=numerator)])
        elif p.get("pivot_eligible_field"):
            raise ValueError("设置转化分母后还需指定分子布尔列")
        return AnalysisSpec(dimensions=required,measures=ops)

    def build_query(self, definition, context):
        return None

    def normalize(self, definition, response, context):
        with localcontext() as ctx:
            ctx.prec=55
            return matrices(definition.params,response)


@dataclass
class Cell:
    records: int = 0
    amount: Decimal | None = None
    subjects: set = field(default_factory=set)
    eligible: int = 0
    converted: int = 0

    def add(self, fact, subject_field):
        self.records += fact["records"]
        value=decimal(fact.get("amount"))
        if value is not None:
            self.amount=(self.amount or Decimal(0))+value
        if subject_field:
            subject=fact.get(subject_field)
            if subject is not None and subject!="":
                self.subjects.add(identical_key(subject))
        self.eligible+=fact.get("eligible",0)
        self.converted+=fact.get("converted",0)

    def result(self):
        return dict(records=self.records,amount=numeric(self.amount),unique=len(self.subjects),
                    rate=ratio(Decimal(self.converted),Decimal(self.eligible)))


def field_id(axis, value, metric):
    return "p_" + sha256((axis+":"+identical_key(value)).encode()).hexdigest()[:24] + "_" + metric


def view(vertical,horizontal,cells,margins,whole,measures,row_name,col_name,toggles,reverse):
    end_tot,footer,grand=toggles
    name_row,name_col=(col_name,row_name) if reverse else (row_name,col_name)
    if reverse:
        vertical,horizontal=horizontal,vertical
    keys = sorted(vertical, key=lambda k:value_order(vertical[k]))
    columns = sorted(horizontal, key=lambda k:value_order(horizontal[k]))
    count = len(columns)*len(measures)+ (len(measures) if end_tot or grand else 0)
    if count>MAX_VISIBLE_COLUMNS or len(keys)>MAX_VISIBLE_ROWS or count*len(keys)>MAX_PIVOT_CELLS:
        return [],{},f"「{name_row} × {name_col}」有 {len(keys)} 行、{count} 个数据列，范围太宽，请缩小来源或切换方向"
    show_sum_column=end_tot or grand
    schemas={"pivot_group":name_row,"pivot_kind":"行类型"}
    col_keys={}
    for k in columns:
        title=display(horizontal[k])
        col_keys[k]={metric:field_id(name_col,horizontal[k],metric) for metric in measures}
        schemas.update({v:f"{title} · {MEASURES[metric]}" for metric,v in col_keys[k].items()})
    if show_sum_column:
        schemas.update({f"all_{m}":f"总计列 · {MEASURES[m]}" for m in measures})
    if not vertical or not horizontal:
        return [],schemas,None

    def assign(data, keys_to_write, info):
        values = info.result() if info is not None else {}
        for metric,key in keys_to_write.items():
            data[key]=values.get(metric)

    data=[]
    for k in keys:
        o={"pivot_group":display(vertical[k]),"pivot_kind":"分组"}
        for c in columns:
            assign(o,col_keys[c],cells.get((c,k) if reverse else (k,c)))
        if show_sum_column:
            assign(o,{m:f"all_{m}" for m in measures},margins[int(reverse)].get(k) if end_tot else None)
        data.append(o)
    if footer or grand:
        o={"pivot_group":"总计" if grand else "列小计","pivot_kind":"汇总"}
        for c in columns:
            assign(o,col_keys[c],margins[int(not reverse)].get(c) if footer else None)
        if show_sum_column:
            assign(o,{m:f"all_{m}" for m in measures},whole if grand else None)
        data.append(o)
    return data,schemas,None


def matrices(p,response):
    row,col,measures=pivot_fields(p)
    piv={"pivotSeries":True,"pivotAxes":{"rows":f"{row} × {col}","transposed":f"{col} × {row}"}}
    if response.get("complete") is not True or response.get("approximate") is not False:
        return dict(piv,rows=[],transposed=[],status="incomplete",scope="来源不完整，不计算透视或合计。")
    subj=p.get("pivot_distinct_field")
    subj_col = ("axis_row" if subj == row and not p.get("pivot_row_grain") else
                "axis_col" if subj == col and not p.get("pivot_column_grain") else "subject" if subj else None)
    row_vals,col_vals={},{}
    values=defaultdict(Cell)
    row_stats,col_stats=defaultdict(Cell),defaultdict(Cell)
    whole=Cell()
    for fact in response.get("items",()):
        a,b=fact["axis_row"],fact["axis_col"]
        r,c=identical_key(a),identical_key(b)
        row_vals[r],col_vals[c]=a,b
        for target in (values[r,c],row_stats[r],col_stats[c],whole):
            target.add(fact,subj_col)
    totals=[p.get(f"pivot_{key}_total",True) for key in ("row","column","grand")]
    a,al,aw=view(row_vals,col_vals,values,(row_stats,col_stats),whole,measures,row,col,totals,False)
    b,bl,bw=view(row_vals,col_vals,values,(row_stats,col_stats),whole,measures,row,col,(totals[1],totals[0],totals[2]),True)
    evidence={"numerator":whole.converted,"denominator":whole.eligible} if "rate" in measures else None
    scope="缺少交叉组合留空；真实零照常显示。去重按原始对象并集，转化率用原始分子／分母重算。汇总取自指标查询范围，不随表格展示筛选改变。"
    if warning := aw or bw:
        scope += " " + "；".join(w for w in (aw,bw) if w)
    return dict(piv,rows=a,transposed=b,status="ok" if a or b else "wide" if warning else "empty",scope=scope,
                pivotLabels={"rows":al,"transposed":bl},pivotLimits={"rows":aw,"transposed":bw},
                totalRecords=whole.records,totalAmount=numeric(whole.amount),totalDistinct=len(whole.subjects) if subj else None,
                conversionEvidence=evidence)
