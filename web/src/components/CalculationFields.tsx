import { useMemo } from "react";
import { Button, Input } from "antd";
import { sourceReason } from "../projectionInput";
import type { ModuleSchema } from "../types";
import type { PoolField } from "../useProfile";
import "./FileAnalysis.css";

type Draft=Record<string,unknown>;
type Ref={name?:string; source?:string; path?:string};
type Rule={when:string; then:string};
type Defs=Record<string,Record<string,unknown>>;
const refs=(v:unknown):Ref[]=>Array.isArray(v)?v:[];
const clauses=(v:unknown):Rule[]=>Array.isArray(v)?v:[{when:"",then:""}];
const special=new Set(["null","true","false","and","or","__proto__","prototype","constructor"]);
const nameCheck=(v:string)=>/^[_\p{L}][\p{L}\p{N}\p{M}_]*$/u.test(v) && !special.has(v);
const rawText=(v:unknown)=>typeof v==="string"?v:"";

export function calculationDefinition(mode:string,draft:Draft) {
  const scalar=mode==="metric_formula",conditional=mode==="case_calculation";
  const linked=refs(draft.calcRefs);
  const pairs=linked.map(r=>[r.name?.trim()||"", (scalar?r.path:r.source)||""]);
  const list=clauses(draft.calcRules);
  const names=pairs.map(x=>x[0]);
  const ok=names.every(nameCheck) && new Set(names).size===names.length && linked.every((r,i)=>!!r.source&&!!pairs[i][1])
    && (conditional ? list.every(line=>line.when.trim()&&line.then.trim()) && !!rawText(draft.calcDefault).trim()
      : !!rawText(draft.calcExpression).trim());
  const parameters:Draft={formula_bindings:pairs.map(([k,v])=>k+"="+v)};
  if (draft.calcLabel) parameters.formula_label=draft.calcLabel;
  if (scalar) parameters.formula_percent=draft.calcPercent===true;
  else {
    if (draft.calcGroup) parameters.formula_group_field=draft.calcGroup;
    if (draft.calcIdentity) parameters.formula_row_field=draft.calcIdentity;
  }
  if (conditional) {
    parameters.case_conditions=list.map(c=>c.when);
    parameters.case_results=list.map(c=>c.then);
    parameters.case_default=draft.calcDefault;
    parameters.case_kind=draft.calcKind==="number"?"number":"text";
  } else parameters.formula_expression=draft.calcExpression;
  return {ok,params:parameters,inputs:scalar?Object.fromEntries(linked.map((r,i)=>[names[i],r.source||""])):undefined};
}

function scalarPaths(item:Record<string,unknown>|undefined,schemas:Map<string,ModuleSchema>) {
  if(!item)return [];
  const name=String(item.module);
  if(name==="aggregate"&&Array.isArray(item.measures)&&(!Array.isArray(item.dimensions)||!item.dimensions.length))
    return (item.measures as {key:string}[]).map(m=>"values."+m.key);
  const r=schemas.get(name)?.result_schema as {scalars?:Record<string,{type?:string}>}|undefined;
  return Object.entries(r?.scalars||{}).filter(([,v])=>["integer","number"].includes(v.type||"")).map(([k])=>k);
}

export function CalculationFields({mode,draft,change,defs,modules,fields,owner,busy,local}:{
  mode:string;draft:Draft;change:(d:Draft)=>void;defs:Defs;modules:ModuleSchema[];fields:PoolField[];
  owner:string;busy:boolean;local:boolean;
}) {
  const scalar=mode==="metric_formula",conditional=mode==="case_calculation";
  const schemas=useMemo(()=>new Map(modules.map(m=>[m.name,m])),[modules]);
  const allowed=Object.entries(defs).filter(([id,d])=>!!scalarPaths(d,schemas).length&&!sourceReason(id,owner,defs,schemas,local,new Set(),true));
  const numeric=new Set(["integer","number","float","long","double","short"]);
  const linked=refs(draft.calcRefs);
  const list=clauses(draft.calcRules);
  const changeRef=(i:number,q:Ref)=>change({...draft,calcRefs:linked.map((r,j)=>i===j?{...r,...q}:r)});
  const set=(key:string,value:unknown)=>change({...draft,[key]:value});
  const possible=fields.filter(f=>numeric.has(f.type)||(conditional&&["keyword","string","boolean"].includes(f.type)));
  const editClause=(i:number,v:Partial<Rule>)=>set("calcRules",list.map((r,j)=>i===j?{...r,...v}:r));
  const move=(i:number)=>{
    if(i<1)return;
    const next=[...list];[next[i-1],next[i]]=[next[i],next[i-1]];
    change({...draft,calcRules:next,calcBefore:list});
  };
  const renderField=(key:string,title:string)=>{
    return <label>{title}<select aria-label={title} value={rawText(draft[key])} onChange={e=>set(key,e.target.value)}>
      <option value="">不指定</option>
      {fields.map(f=><option key={f.name} value={f.name}>{f.alias||f.name}</option>)}
    </select></label>
  };
  return <fieldset className="measure-options" disabled={busy}>
    <legend>{scalar?"引用已保存的标量":conditional?"逐行匹配规则":"逐行计算"}</legend>
    <p className="metric-note">{scalar?"用下面的引用名写公式。指标显示名改动不会影响绑定。"
      :"每个引用只能来自当前数据的同一行。不会覆盖原字段。"}</p>
    {linked.map((r,i)=><div className="measure-line" key={i}>
      <Input aria-label={"引用名 "+(i+1)} value={r.name||""} maxLength={30}
        placeholder="如 收入" onChange={e=>changeRef(i,{name:e.target.value})}/>
      <select aria-label={"引用来源 "+(i+1)} value={r.source||""} onChange={e=>{
        const source=e.target.value;
        const paths=scalarPaths(defs[source],schemas);
        changeRef(i,{source,path:scalar&&paths.length===1?paths[0]:""});
      }}>
        <option value="">选择来源</option>
        {scalar?allowed.map(([id,d])=><option value={id} key={id}>{d.title?String(d.title)+"（"+id+"）":id}</option>)
          :possible.map(f=><option key={f.name} value={f.name}>{f.alias||f.name}</option>)}
      </select>
      {scalar&&<select aria-label={"引用数值路径 "+(i+1)} value={r.path||""} onChange={e=>changeRef(i,{path:e.target.value})}>
        <option value="">选择数值</option>
        {scalarPaths(defs[r.source||""],schemas).map(path=><option key={path} value={path}>{path}</option>)}
      </select>}
      <Button type="text" danger aria-label={"移除引用 "+(i+1)}
        onClick={()=>set("calcRefs",linked.filter((_,j)=>i!==j))}>移除</Button>
    </div>)}
    <Button size="small" disabled={busy||linked.length>=(scalar?8:4)} onClick={()=>set("calcRefs",[...linked,{}])}>增加引用</Button>
    {conditional?<>
      <label>返回类型<select aria-label="返回类型" value={draft.calcKind==="number"?"number":"text"} onChange={e=>set("calcKind",e.target.value)}>
        <option value="text">文本</option><option value="number">数值</option>
      </select></label>
      <p className="metric-note">条件可用 ==、&gt;=、and、or；空值写 null，文本加双引号。按从上到下顺序，只执行首个命中的返回值。</p>
      {list.map((r,i)=><div className="measure-line" key={i}>
        <Input aria-label={"条件 "+(i+1)} maxLength={480} value={r.when} placeholder={'如 时长 >= 4 and 紧急 == true'}
          onChange={e=>editClause(i,{when:e.target.value})}/>
        <Input aria-label={"返回 "+(i+1)} maxLength={480} value={r.then} placeholder={'如 "优先"'}
          onChange={e=>editClause(i,{then:e.target.value})}/>
        <Button size="small" disabled={!i||busy} aria-label={"上移规则 "+(i+1)} onClick={()=>move(i)}>上移</Button>
        <Button type="text" danger disabled={list.length<=1||busy} aria-label={"删除规则 "+(i+1)}
          onClick={()=>set("calcRules",list.filter((_,j)=>i!==j))}>删除</Button>
      </div>)}
      <div className="measure-line">
        <Button size="small" disabled={list.length>=12||busy} onClick={()=>set("calcRules",[...list,{when:"",then:""}])}>增加规则</Button>
        {Array.isArray(draft.calcBefore)&&<Button size="small" onClick={()=>change({...draft,calcRules:draft.calcBefore,calcBefore:undefined})}>撤回规则换位</Button>}
      </div>
      <label>兜底返回<Input aria-label="兜底返回" maxLength={480} value={rawText(draft.calcDefault)}
        placeholder={'如 "正常" 或 null'} onChange={e=>set("calcDefault",e.target.value)}/></label>
    </>:<label>公式表达式<Input aria-label="公式表达式" maxLength={480} value={rawText(draft.calcExpression)}
      placeholder={scalar?"(收入−成本−费用)/收入":"数量×单价"} onChange={e=>set("calcExpression",e.target.value)}/></label>}
    <label>新列名称<Input aria-label="新列名称" maxLength={40} value={rawText(draft.calcLabel)}
      onChange={e=>set("calcLabel",e.target.value)}/></label>
    {scalar?<label><input type="checkbox" checked={draft.calcPercent===true} onChange={e=>set("calcPercent",e.target.checked)}/>显示为百分比</label>
      :<>{renderField("calcGroup","计算后分组")}{renderField("calcIdentity","原记录键")}</>}
  </fieldset>;
}
