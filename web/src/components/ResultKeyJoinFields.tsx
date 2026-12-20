import { useState } from "react";
import { previewMetric, humanError } from "../api";
import { sourceReason } from "../projectionInput";
import type { ModuleSchema } from "../types";

type Draft=Record<string,unknown>;
type Role="left"|"right";
type Field={type?:string;unit?:string;group?:boolean};
type Candidate={rowSets:Record<string,Record<string,Field>>;data:Draft};
type Side={source:string; rows:string; keys:string[]; columns:{field:string; name:string}[]};
const roles: Role[]=["left","right"];
const title={left:"左表",right:"右表"};
const array=(value:unknown):string[]=>Array.isArray(value)?value.filter(x=>typeof x==="string"):[];
const object=(value:unknown):value is Draft=>!!value&&typeof value==="object"&&!Array.isArray(value);
const valid=(name:string)=>/^[A-Za-z][A-Za-z0-9_-]{0,79}$/.test(name)&&!["constructor","prototype","join_state"].includes(name);
const declared=(value:unknown): Candidate["rowSets"]=>object(value)?value as Candidate["rowSets"]:{};
const loadSide=(saved:Draft,r:Role):Side=>({
  source:String(saved[`join_${r}_id`]||""), rows:String(saved[`join_${r}_rows`]||""),
  keys:array(saved[`join_${r}_keys`]),
  columns:array(saved[`join_${r}_columns`]).map(s=>{const [field,name]=s.split("=");return {field,name};}),
});
const newRow=()=>({field:"",name:""});
const planValues=["join_keys","join_mode","join_sort","join_direction","join_left_rows","join_right_rows",
  "join_left_keys","join_right_keys","join_left_columns","join_right_columns"];
export function joinInputs(draft:Draft){
  return typeof draft.join_left_id==="string"&&draft.join_left_id&&typeof draft.join_right_id==="string"&&draft.join_right_id
    ? {left:draft.join_left_id,right:draft.join_right_id}:undefined;
}
export function joinParams(draft:Draft){
  return Object.fromEntries(planValues.filter(k=>draft[k]!=null&&draft[k]!=="").map(k=>[k,draft[k]]));
}
export function ResultKeyJoinFields({profile,local,defs,modules,ownerId,busy,saved,onChange}:{
  profile:string; local:boolean; defs:Record<string,Draft>; modules:ModuleSchema[]; ownerId:string;
  busy:boolean; saved:Draft; onChange:(value:Draft)=>void;
}){
  const [sources,setSources]=useState<Record<Role,Side>>({left:loadSide(saved,"left"),right:loadSide(saved,"right")});
  const [obtained,setObtained]=useState<Partial<Record<Role,Candidate>>>({});
  const [notes,setNotes]=useState<Partial<Record<Role,string>>>({});
  const [reading,setReading]=useState<Role|null>(null);
  const [outKeys,setOutKeys]=useState(array(saved.join_keys));
  const [mode,setMode]=useState(String(saved.join_mode||"left"));
  const [sort,setSort]=useState(String(saved.join_sort||""));
  const [direction,setDirection]=useState(String(saved.join_direction||"asc"));
  const [changed,setChanged]=useState(false);
  const schemas=new Map(modules.map(x=>[x.name,x]));
  const edit=(role:Role,value:Partial<Side>)=>{
    setSources(prior=>({...prior,[role]:{...prior[role],...value}}));setChanged(true);
  };
  const read=async(role:Role)=>{
    const side=sources[role];
    if(!side.source||busy||reading)return;
    const id=side.source;
    setReading(role);
    setNotes(n=>({...n,[role]:""}));
    try {
      const r=await previewMetric(profile,{...defs[id],id});
      if(r.mock||r.error||r.requiresLLM||!object(r.data)||r.data._error)
        throw new Error(humanError(r.error||r.reason||"未取得真实结果"));
      const data=r.data;
      const schema=object(r.result_schema)?r.result_schema:{};
      const allowed=object(schema.composableColumns)?schema.composableColumns:{};
      const rowSets=Object.fromEntries(array(schema.composableRowSets).flatMap(key=>{
        const fields=declared(schema.rowSets)[key];
        const columns=array(allowed[key]);
        return fields&&columns.length&&Array.isArray(data[key])
          ? [[key,Object.fromEntries(Object.entries(fields).filter(([name])=>columns.includes(name)))]]:[];
      }));
      const key=side.rows in rowSets?side.rows:Object.keys(rowSets)[0]||"";
      const fields=rowSets[key]||{};
      const keys=Object.keys(fields).filter(k=>fields[k]?.group);
      setObtained(p=>({...p,[role]:{rowSets,data}}));
      const stillValid=side.columns.filter(c=>fields[c.field]&&["integer","number"].includes(fields[c.field].type||""));
      edit(role,{rows:key,keys:keys.map((_,i)=>keys.includes(side.keys[i])?side.keys[i]:""),
        columns:stillValid.length?stillValid:[newRow()]});
      if(!key)setNotes(n=>({...n,[role]:"没有声明可关联的实际行集。"}));
      else {
        const coverage=object(schema.compositionCoverage)?schema.compositionCoverage:{};
        if(coverage[key]!=="complete")setNotes(n=>({...n,[role]:"当前没有完整性证据。最终试跑不会用这份结果补数或出表。"}));
      }
    }catch(e){
      setObtained(p=>({...p,[role]:undefined}));
      setNotes(n=>({...n,[role]:"不能读取来源："+humanError(e)}));
    }finally{setReading(null);}
  };
  const locked=busy||!!reading;
  const n=sources.left.keys.length;
  const outputs=Array.from({length:n},(_,i)=>outKeys[i]??`key_${i+1}`);
  const cols=roles.flatMap(r=>sources[r].columns.map(x=>x.name));
  const names=[...outputs,...cols];
  const grain=(r:Role)=>Object.entries(obtained[r]?.rowSets[sources[r].rows]??{}).filter(([,f])=>f.group).map(([k])=>k);
  const sideReady=(r:Role)=>{
    const s=sources[r],g=grain(r);
    const fields=obtained[r]?.rowSets[s.rows]??{};
    return !!s.source&&!!s.rows&&g.length===n&&new Set(s.keys).size===n&&s.keys.every(k=>g.includes(k))
      &&s.columns.length>0&&s.columns.every(({field})=>["integer","number"].includes(fields[field]?.type||""))
      &&new Set(s.columns.map(c=>c.field)).size===s.columns.length;
  };
  const ready=n>0&&n<=4&&roles.every(sideReady)&&names.every(valid)&&new Set(names).size===names.length
    &&(sources.left.source!==sources.right.source||sources.left.rows!==sources.right.rows)&&(!sort||names.includes(sort));
  const apply=()=>{
    const result:Draft={...saved,join_keys:outputs,join_mode:mode,join_sort:sort,join_direction:direction};
    for(const r of roles){
      const {source,rows,keys,columns}=sources[r];
      Object.assign(result,{[`join_${r}_id`]:source,[`join_${r}_rows`]:rows,[`join_${r}_keys`]:keys,
        [`join_${r}_columns`]:columns.map(c=>c.field+"="+c.name)});
    }
    onChange(result);setChanged(false);
  };
  return <fieldset className="metric-param" aria-label="复合键关联配置">
    <legend>按业务键横向关联两份结果</legend>
    <p>选择同粒度的公开行集，按从左到右的键映射。重键阻断；未报告、空键和未匹配留空，真实零保留。不重算上游度量。</p>
    {!!saved.join_left_rows&&<p role="status">当前已应用：{String(saved.join_left_id)} / {String(saved.join_left_rows)}，{String(saved.join_right_id)} / {String(saved.join_right_rows)}</p>}
    {roles.map(r=>{
      const label=title[r],s=sources[r],sets=obtained[r]?.rowSets??{},fields=sets[s.rows]??{};
      const measures=Object.entries(fields).filter(([,spec])=>["integer","number"].includes(spec.type||""));
      return <fieldset key={r}><legend>{label}</legend>
        <label>{label}指标 <select aria-label={label+"指标"} disabled={locked} value={s.source} onChange={e=>{
          edit(r,{source:e.target.value,rows:"",keys:[],columns:[newRow()]});
          setObtained(p=>({...p,[r]:undefined}));setNotes(p=>({...p,[r]:""}));
        }}><option value="">请选择</option>{Object.entries(defs).map(([id,item])=>{
          const why=sourceReason(id,ownerId,defs,schemas,local,new Set(),true);
          return <option key={id} value={id} disabled={!!why}>{String(item.title||id)} ({id}){why?" · "+why:""}</option>;
        })}</select></label>
        <button type="button" disabled={locked||!s.source} onClick={()=>void read(r)}>读取{label}公开行集</button>
        {notes[r]&&<p role="status">{notes[r]}</p>}
        {!!Object.keys(sets).length&&<label>{label}行集 <select aria-label={label+"行集"} disabled={locked} value={s.rows} onChange={e=>{
          const next=e.target.value;
          edit(r,{rows:next,keys:Object.values(sets[next]).filter(f=>f.group).map(()=>""),columns:[newRow()]});
        }}>{Object.keys(sets).map(k=><option value={k} key={k}>{k}（实际 {Array.isArray(obtained[r]?.data[k])?(obtained[r]?.data[k] as []).length:0} 行）</option>)}</select></label>}
        {s.keys.map((k,i)=><label key={i}>{label}第{i+1}个键 <select aria-label={label+"键 "+(i+1)} value={k} disabled={locked}
          onChange={e=>edit(r,{keys:s.keys.map((v,j)=>i===j?e.target.value:v)})}>
          <option value="">请选择</option>{grain(r).map(k=><option value={k} key={k}>{k}</option>)}
        </select></label>)}
        {!!s.rows&&s.columns.map((c,i)=><div key={i}>
          <label>{label}度量<select aria-label={label+"度量 "+(i+1)} value={c.field} disabled={locked} onChange={e=>
            edit(r,{columns:s.columns.map((x,j)=>i===j?{...x,field:e.target.value}:x)})}>
            <option value="">请选择</option>{measures.map(([k,m])=><option value={k} key={k}>{k}{m.unit?" · "+m.unit:""}</option>)}
          </select></label>
          <label>输出列 ID <input aria-label={label+"输出列 "+(i+1)} maxLength={80} value={c.name} disabled={locked}
            onChange={e=>edit(r,{columns:s.columns.map((x,j)=>i===j?{...x,name:e.target.value}:x)})}/></label>
          {s.columns.length>1&&<button type="button" disabled={locked} onClick={()=>edit(r,{columns:s.columns.filter((_,j)=>j!==i)})}>移除{label}度量 {i+1}</button>}
        </div>)}
        {!!measures.length&&s.columns.length<20&&<button type="button" disabled={locked}
          onClick={()=>edit(r,{columns:[...s.columns,newRow()]})}>添加{label}度量</button>}
      </fieldset>;
    })}
    {outputs.map((key,i)=><label key={i}>输出键 {i+1} <input aria-label={"输出键 "+(i+1)} value={key} maxLength={80}
      disabled={locked} onChange={e=>{setOutKeys(outputs.map((value,j)=>i===j?e.target.value:value));setChanged(true);}}/></label>)}
    <label>连接方式 <select aria-label="连接方式" disabled={locked} value={mode} onChange={e=>{setMode(e.target.value);setChanged(true);}}>
      <option value="left">保留左表</option><option value="full">保留两侧全部</option>
    </select></label>
    <label>结果排序列 <select aria-label="结果排序列" value={sort} disabled={locked}
      onChange={e=>{setSort(e.target.value);setChanged(true);}}>
      <option value="">按复合键</option>{[...new Set(names.filter(valid))].map(k=><option key={k} value={k}>{k}</option>)}
    </select></label>
    {sort&&<label>排序方向 <select aria-label="关联排序方向" value={direction} disabled={locked}
      onChange={e=>{setDirection(e.target.value);setChanged(true);}}>
      <option value="asc">从低到高</option><option value="desc">从高到低</option>
    </select></label>}
    {changed&&<p>更换配置尚未应用，原应用绑定不变。先应用，再试跑并保存。</p>}
    <button type="button" disabled={locked||!ready} onClick={apply}>应用复合键配置</button>
  </fieldset>
}
