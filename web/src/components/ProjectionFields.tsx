import { Button, Input, Select } from "antd";
import { useMemo, useState } from "react";
import { humanError, previewMetric } from "../api";
import { aliasOf } from "../catalogInfo";
import { composableSets, resultSets, sourceReason, type ComposableSet, type ProjectionColumn, type RowSet } from "../projectionInput";
import type { ModuleSchema } from "../types";

type Defs=Record<string,Record<string,unknown>>;
type SavedColumn = ProjectionColumn & {source_key?:string};
export type ProjectionBinding={source_id:string;row_set:string;key_column?:string;value_column?:string;key_name?:string;value_name?:string;
  projection_columns?:ProjectionColumn[]};

export function ProjectionFields({profile,local,defs,modules,ownerId,busy,saved,onChange}:{
  profile:string; local:boolean; defs:Defs; modules:ModuleSchema[]; ownerId:string; busy:boolean;
  saved:Record<string,unknown>; onChange:(next:ProjectionBinding)=>void;
}) {
  const schemas=useMemo(()=>new Map(modules.map(x=>[x.name,x])),[modules]);
  const [candidate,setCandidate]=useState("");
  const [loading,setLoading]=useState(false);
  const [sets,setSets]=useState<(RowSet|ComposableSet)[]>([]);
  const [many,setMany]=useState(Array.isArray(saved.projection_columns));
  const [measures,setMeasures]=useState<string[]>([]);
  const [rowSet,setRowSet]=useState("");
  const [key,setKey]=useState("");
  const [measure,setMeasure]=useState("");
  const [keyName,setKeyName]=useState("key");
  const [valueName,setValueName]=useState("value");
  const [note,setNote]=useState("");
  const name=(id:string)=>String(defs[id]?.title||id);
  const choices=Object.keys(defs).map(id=>{
    const why=sourceReason(id,ownerId,defs,schemas,local,new Set(),many);
    const display=name(id)+(name(id)===id?"":"（"+id+"）");
    return {value:id,label:display+(why?" · "+why:" · "+aliasOf(String(defs[id].module))),disabled:!!why};
  });
  const selected=sets.find(s=>s.key===rowSet);
  const typed=selected&&"columns" in selected?selected:undefined;
  const bindingId=typeof saved.source_id==="string"?saved.source_id:"";
  const savedCols=Array.isArray(saved.projection_columns)?saved.projection_columns as SavedColumn[]:[];
  const sameBinding=candidate===bindingId&&rowSet===saved.row_set;
  const readKey=(column:SavedColumn)=>column.source_key??column.key;
  const output:SavedColumn[]=(typed?.columns.filter(c=>c.group||measures.includes(c.key))??[]).map(c=>{
    const existing=sameBinding?savedCols.find(old=>readKey(old)===c.key):undefined;
    return existing?.source_key?{...c,key:existing.key,source_key:c.key}:c;
  });
  const allowedCandidate=choices.find(x=>x.value===candidate&&!x.disabled);
  const blocked=busy||loading;
  const load=async()=>{
    if(!allowedCandidate)return;
    setLoading(true);setSets([]);setNote("");
    try{
      const m=await previewMetric(profile,{...defs[candidate],id:candidate});
      const data=m.data as Record<string,unknown>|undefined;
      if(m.mock||m.error||m.requiresLLM||!data||data._error){
        setNote("未能读取真实上游： "+humanError(m.error||data?._error||m.reason||"没有可用结果"));
        return;
      }
      const available=many?composableSets(data,m.result_schema):resultSets(data,m.result_schema);
      setSets(available);
      const first=available.find(x=>x.key===saved.row_set)||available[0];
      if(!first){setNote(many?"此上游没有服务端声明的可组合公开行集；可展示的行不等于可绑定。":"此上游当前不返回非空行集");return;}
      setRowSet(first.key);
      setKey(typeof saved.key_column==="string"&&first.keys.includes(saved.key_column)?saved.key_column:"");
      setMeasure(typeof saved.value_column==="string"&&first.numeric.includes(saved.value_column)?saved.value_column:"");
      if(many){
        const current=candidate===bindingId&&first.key===saved.row_set;
        const bound=(column:SavedColumn)=>current?readKey(column):column.key;
        setMeasures(first.numeric.filter(k=>savedCols.some(c=>bound(c)===k&&!c.group)));
        if(savedCols.some(c=>!first.keys.includes(bound(c))))setNote("候选来源缺少原绑定字段；重新选择前不会改变原绑定。");
        return;
      }
      const absent=[...new Set([saved.key_column,saved.value_column])].filter((s):s is string=>typeof s==="string"&&!first.keys.includes(s));
      if(absent.length)setNote("候选来源缺少列："+absent.join("、")+"。原绑定仍可试跑；重新映射后再应用。");
      else if(typeof saved.value_column==="string"&&!first.numeric.includes(saved.value_column)){
        setNote("候选来源的「"+saved.value_column+"」不是数值列，原绑定不变。");
      } else if(data.complete===false||data.truncated||data.approximate||data.rows_omitted){
        setNote("来源返回部分或近似结果，投影会保留这项说明。");
      }
    }catch(e){
      setNote("读取上游失败："+humanError(e));
    }finally{setLoading(false)}
  };
  const changeSource=(source:string)=>{
    setKeyName(String(saved.key_name || "key"));
    setValueName(String(saved.value_name || "value"));
    setCandidate(source||"");setSets([]);setNote("");setRowSet("");setKey("");setMeasure("");setMeasures([]);
  };
  const options=(keys:string[])=>keys.map(value=>({value,label:value}));
  const targets=[keyName.trim(),valueName.trim()];
  const invalid=targets.findIndex(n=>!n || /[.\[\]\r\n\t]/.test(n) || ["__proto__","prototype","constructor"].includes(n));
  const problem=invalid>=0 ? (invalid ? "数值" : "标签")+"列名不能为空、保留字或包含路径符号" :
    targets[0]===targets[1] ? "数值列名与标签列名重复，请使用不同名称" : "";
  const stageKeys=key&&measure&&key!==measure?[key,measure]:[];
  return <section className="metric-param" aria-label="组合分析来源配置">
    <p className="metric-note">先看来源返回的行和数值列，再绑定。已保存的来源按指标 ID 引用。</p>
    {bindingId&&<p role="status">当前绑定：{name(bindingId)}（{bindingId}） · {String(saved.row_set)} ·
      {Array.isArray(saved.projection_columns)
        ? savedCols.map(c=>c.source_key?readKey(c)+" → "+c.key:c.key).join("、")
        : `${String(saved.key_column)} → ${String(saved.key_name || "key")}，${String(saved.value_column)} → ${String(saved.value_name || "value")}`}</p>}
    <label>投影模式
      <Select aria-label="投影模式" value={many?"declared":"legacy"} disabled={blocked}
        options={[{value:"legacy",label:"原有两列"},{value:"declared",label:"声明多列（保留粒度）"}]}
        onChange={mode=>{setMany(mode==="declared");changeSource("");}} />
    </label>
    <label>上游结果
      <Select aria-label="上游结果" placeholder="选择已存在的指标" allowClear showSearch
        optionFilterProp="label" style={{width:"100%"}} value={candidate||undefined}
        options={choices} disabled={blocked} onChange={changeSource} />
    </label>
    <div className="metric-actions">
      <Button size="small" disabled={!allowedCandidate||blocked} loading={loading} onClick={load}>读取可用行集</Button>
      {!!candidate&&<Button size="small" disabled={blocked} onClick={()=>changeSource("")}>取消更换</Button>}
    </div>
    {note&&<p role="status" className="metric-note">{note}</p>}
    {!!selected&&<>
      <label>行集
        <Select aria-label="结果行集" value={rowSet} disabled={blocked}
          onChange={v=>{setRowSet(v);setKey("");setMeasure("");setMeasures([])}} style={{width:"100%"}}
          options={sets.map(s=>({value:s.key,label:s.key+"（"+s.count+" 行）"}))} />
      </label>
      {many&&typed ? <>
        <p className="metric-note">粒度列（全部保留）：{typed.columns.filter(c=>c.group).map(c=>c.key).join("、")}</p>
        <label>数值度量
          <Select mode="multiple" aria-label="选择公开数值列" value={measures} disabled={blocked}
            onChange={setMeasures} style={{width:"100%"}} options={typed.columns.filter(c=>!c.group)
              .map(c=>({value:c.key,label:c.key+(c.unit?`（${c.unit}）`:"")}))} />
        </label>
        <p role="status">{typed.coverage==="complete"?"上游已证实完整":typed.coverage==="limited"?
          "上游已截断或近似，仅已返回行":"上游完整性未知，仅已观察行"}</p>
        {!typed.count&&<p className="metric-note">当前返回 0 行，按公开列契约配置；不添加示例。</p>}
        {output.length>0&&<div className="sequence-scroll"><table aria-label="拟投影公开行" className="sequence-table">
          <thead><tr>{output.map(c=><th key={c.key}>{c.key}</th>)}</tr></thead>
          <tbody>{typed.rows.map((r,i)=><tr key={i}>{output.map(c=><td key={c.key}>{r[readKey(c)]==null?"缺失":String(r[readKey(c)])}</td>)}</tr>)}</tbody>
        </table></div>}
        <Button size="small" disabled={blocked||!candidate||!measures.length}
          onClick={()=>{onChange({source_id:candidate,row_set:rowSet,projection_columns:output,
            key_column:undefined,value_column:undefined,key_name:undefined,value_name:undefined});changeSource("")}}>应用绑定</Button>
      </> : <>
      <label>标签列
        <Select aria-label="结果标签列" value={key||undefined} disabled={blocked}
          onChange={setKey} style={{width:"100%"}} options={options(selected.keys)} />
      </label>
      <label>数值列
        <Select aria-label="结果数值列" value={measure||undefined} disabled={blocked}
          onChange={setMeasure} style={{width:"100%"}} options={options(selected.numeric.filter(x=>x!==key))} />
      </label>
      {!selected.count&&<p className="metric-note">当前 0 行，按列定义配置。不会补入示例数据。</p>}
      <div style={{display:"flex",gap:12}}>
        <label>输出标签列名<Input aria-label="输出标签列名" disabled={blocked} maxLength={80} value={keyName} onChange={e=>setKeyName(e.target.value)} /></label>
        <label>输出数值列名<Input aria-label="输出数值列名" disabled={blocked} maxLength={80} value={valueName} onChange={e=>setValueName(e.target.value)} /></label>
      </div>
      {problem&&<p role="alert" className="metric-error">{problem}</p>}
      {!!stageKeys.length&&<div className="sequence-scroll"><table aria-label="拟投影前五行" className="sequence-table">
        <thead><tr>{stageKeys.map((k,i)=><th key={k}>{targets[i]}</th>)}</tr></thead>
        <tbody>{selected.rows.map((r,i)=><tr key={i}>{stageKeys.map(k=><td key={k}>{r[k]==null?"缺失":String(r[k])}</td>)}</tr>)}</tbody>
      </table></div>}
      <Button size="small" disabled={blocked||!!problem||!candidate||!stageKeys.length||!selected.numeric.includes(measure)}
        onClick={()=>{onChange({source_id:candidate,row_set:rowSet,key_column:key,value_column:measure,key_name:targets[0],value_name:targets[1],projection_columns:undefined});changeSource("")}}>应用绑定</Button>
      </>}
    </>}
  </section>;
}
