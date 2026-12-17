"""Bounded expression grammar. Nothing in an expression executes host code."""
from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal, DecimalException, localcontext
import json
import re

SYMBOLS = re.compile(r"(?:[^\W\d]|_)\w*",re.UNICODE)
NUMBER = re.compile(r"(?:\d+(?:\.\d*)?|\.\d+)",re.ASCII)
OP = {"−":"-", "×":"*", "÷":"/", "≥":">=", "≤":"<=", "≠":"!="}
POWER = {"or":1,"and":2,"==":3,"!=":3,">":3,">=":3,"<":3,"<=":3,"+":4,"-":4,"*":5,"/":5}
RESERVED = {"null","true","false","and","or"}


class ExpressionError(ValueError):
    def __init__(self,pos,message):
        self.pos=pos
        self.detail=message
        super().__init__(f"第 {pos+1} 字：{message}")


@dataclass(frozen=True)
class Node:
    kind: str
    value: object
    pos: int
    args: tuple[Node,...]=()


def tokens(source):
    if not isinstance(source,str) or not source.strip():
        raise ExpressionError(0,"请填写表达式")
    if len(source)>480:
        raise ExpressionError(479,"表达式最多 480 个字符")
    result=[];i=0
    while i<len(source):
        c=source[i]
        if c.isspace():
            i+=1
            continue
        if c=='"':
            try:
                value, n=json.JSONDecoder().raw_decode(source[i:])
            except json.JSONDecodeError as e:
                raise ExpressionError(i+e.pos,"字符串没有正确结束") from e
            result.append(Node("literal",value,i));i+=n
        elif m:=NUMBER.match(source,i):
            text=m.group()
            if len(text)>40:
                raise ExpressionError(i,"数字太长")
            result.append(Node("literal",Decimal(text),i));i=m.end()
        elif m:=SYMBOLS.match(source,i):
            word=m.group()
            if word in ("true","false","null"):
                result.append(Node("literal",{"true":True,"false":False,"null":None}[word],i))
            else:
                result.append(Node("op" if word in {"and","or"} else "name",word,i))
            i=m.end()
        else:
            why=source[i:i+2]
            if why in ("==","!=","<=",">="):
                result.append(Node("op",why,i));i+=2
            elif c in "+-*/()<>":
                result.append(Node("op",c,i));i+=1
            elif c in OP:
                result.append(Node("op",OP[c],i));i+=1
            else:
                raise ExpressionError(i,f"不支持「{c}」")
        if len(result)>170:
            raise ExpressionError(i,"表达式过于复杂")
    result.append(Node("end","",len(source)))
    return result


def compile_expression(source,names,*,logic=False):
    stream=tokens(source)
    i=0
    def walk(power,depth):
        nonlocal i
        t=stream[i]
        if depth>22:
            raise ExpressionError(t.pos,"括号或表达式嵌套过深")
        i+=1
        if t.kind=="literal":
            if not logic and not isinstance(t.value,Decimal):
                raise ExpressionError(t.pos,"四则公式里只能用数字和数值引用")
            left=t
        elif t.kind=="name":
            if stream[i].value=="(":
                raise ExpressionError(t.pos,"公式不支持调用函数")
            if t.value not in names:
                raise ExpressionError(t.pos,f"找不到引用「{t.value}」")
            left=t
        elif t.value=="(":
            left=walk(1,depth+1)
            if stream[i].value!=")":
                raise ExpressionError(stream[i].pos,"缺少右括号")
            i+=1
        elif t.value in ("+","-"):
            left=Node("unary",t.value,t.pos,(walk(6,depth+1),))
        else:
            raise ExpressionError(t.pos,"这里缺少数字、引用或括号")
        while stream[i].kind=="op" and (strength:=POWER.get(stream[i].value,0))>=power:
            operator=stream[i]
            if not logic and strength<4:
                raise ExpressionError(operator.pos,"四则公式不支持比较或逻辑运算")
            i+=1
            right=walk(strength+1,depth+1)
            if strength==3 and left.kind=="binary" and POWER.get(left.value)==3:
                raise ExpressionError(operator.pos,"请用 and 连接多个比较")
            left=Node("binary",operator.value,operator.pos,(left,right))
        return left
    result=walk(1,0)
    if stream[i].kind!="end":
        raise ExpressionError(stream[i].pos,"这里缺少运算符或有多余括号")
    return result


def inferred(node,kinds):
    if node.kind=="name":
        return kinds[node.value]
    if node.kind=="literal":
        if node.value is None:
            return "null"
        return "bool" if type(node.value) is bool else "text" if type(node.value) is str else "number"
    if node.kind=="unary" or node.value in {"+","-","*","/"}:
        if any(inferred(n,kinds) not in {"number","null"} for n in node.args):
            raise ExpressionError(node.pos,"运算双方必须是数值")
        return "number"
    if node.value in {"and","or"} and any(inferred(n,kinds) not in {"bool","null"} for n in node.args):
        raise ExpressionError(node.pos,"逻辑运算两边必须是条件")
    return "bool"


def evaluate(node,values):
    def visit(n):
        if n.kind=="literal":
            return n.value
        if n.kind=="name":
            return values[n.value]
        left=visit(n.args[0])
        if n.kind=="unary":
            return -as_number(left,n) if n.value=="-" else as_number(left,n)
        op=n.value
        if op=="and":
            return logical(left,n) and logical(visit(n.args[1]),n)
        if op=="or":
            return logical(left,n) or logical(visit(n.args[1]),n)
        right=visit(n.args[1])
        if op in ("==","!="):
            eq=type(left) is type(right) and left==right
            return eq if op=="==" else not eq
        if op in ("<","<=",">",">="):
            if left is None or right is None or type(left) is not type(right) or type(left) is bool:
                return False
            return left<right if op=="<" else left<=right if op=="<=" else left>right if op==">" else left>=right
        a,b=as_number(left,n),as_number(right,n)
        if op=="/" and not b:
            raise ExpressionError(n.pos,"除数为零")
        return a+b if op=="+" else a-b if op=="-" else a*b if op=="*" else a/b

    try:
        with localcontext() as ctx:
            ctx.prec=54
            value=visit(node)
            if isinstance(value,Decimal) and (not value.is_finite() or value.copy_abs()>=Decimal("1e26")):
                raise ExpressionError(node.pos,"结果超出支持的数值范围")
            return value
    except DecimalException as e:
        raise ExpressionError(node.pos,"无法计算该数值") from e


def logical(value,node):
    if value is None:
        return False
    if type(value) is not bool:
        raise ExpressionError(node.pos,"条件必须返回真或假")
    return value


def as_number(value,node):
    if value is None:
        raise ExpressionError(node.pos,"操作数为空")
    if not isinstance(value,Decimal):
        raise ExpressionError(node.pos,"操作数不是数值")
    return value
