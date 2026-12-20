import { useEffect, useState } from "react";
import { auxiliaryEvidence, humanError, previewMetric, type EvidenceInventory } from "../api";

type Draft = Record<string, unknown>;
type Field = {type?:string;group?:boolean;unit?:string};
const str = (value:unknown) => typeof value==="string" ? value : "";
const factId = "evidence_fact_id";
const measureLabels = {value:"当前量",numerator:"分子",denominator:"分母",intersection:"交集"};
const factNames = (mode:unknown) => mode==="classification" ? ["period","parent","child"] : ["period","kind","ref"];

export function evidenceParams(data:Draft, history:boolean){
  const keys = history ? ["history_evidence_source","history_evidence_version"] :
    ["evidence_mode","evidence_source","evidence_version","evidence_model","evidence_fact_rows",
     ...Array.from(new Set([...factNames(data.evidence_mode),...Object.keys(measureLabels)])).map(k=>"evidence_fact_"+k)];
  return Object.fromEntries(keys.filter(k=>data[k]!==""&&data[k]!==undefined&&data[k]!==null).map(k=>[k,data[k]]));
}
export function evidenceInputs(data:Draft):Record<string,string>{
  return str(data[factId]) ? {facts:str(data[factId])} : {};
}
export function evidenceReady(data:Draft) {
  if (!str(data.evidence_source)||!str(data.evidence_mode)) return false;
  if (!str(data[factId])) return true;
  return !!str(data.evidence_fact_rows)&&!!str(data.evidence_fact_value) &&
    factNames(data.evidence_mode).every(k=>!!str(data["evidence_fact_"+k]));
}

export function EvidenceBinding({profile, draft, defs, id, busy, history=false, change}:{
  profile:string; draft:Draft; defs:Record<string,Draft>; id:string; busy:boolean; history?:boolean; change:(next:Draft)=>void;
}){
  const [all,setAll]=useState<EvidenceInventory>();
  const [error,setError]=useState("");
  const [reading,setReading]=useState(false);
  const [sets,setSets]=useState<Record<string,Record<string,Field>>>({});
  useEffect(()=>{
    let live=true;
    auxiliaryEvidence.list(profile).then(r=>{if(live)setAll(r)}).catch(e=>{if(live)setError(humanError(e))});
    return ()=>{live=false};
  },[profile]);
  const sourceKey=history?"history_evidence_source":"evidence_source";
  const versionKey=history?"history_evidence_version":"evidence_version";
  const source=str(draft[sourceKey]);
  const sources=(all?.sources??[]).filter(r=>history?r.mode==="history":r.mode!=="history");
  const latest=sources.filter((item,i)=>sources.findIndex(x=>x.id===item.id)===i);
  const facts=str(draft[factId]);
  const selectedSet=str(draft.evidence_fact_rows);
  const evidenceMode=str(draft.evidence_mode);
  const fields=sets[selectedSet]??{};
  const supplied=(selected:string, candidates:string[])=>selected&&!candidates.includes(selected)?[selected,...candidates]:candidates;
  const changeSource=(value:string)=>{
    const next={...draft,[sourceKey]:value||undefined,[versionKey]:undefined};
    if(history&&value) {
      Object.assign(next,{history_match_mode:"exact_label",history_items:undefined});
    } else if(!history) {
      const kind=latest.find(i=>i.id===value)?.mode;
      if(kind!==evidenceMode) {
        for(const key of Object.keys(next))if(key.startsWith("evidence_fact_"))delete next[key];
        setSets({});Object.assign(next,{evidence_model:undefined,evidence_mode:kind});
      }
    }
    change(next);
  };
  const chooseFacts=(value:string)=>{
    setSets({});
    const next={...draft};
    for(const key of Object.keys(next))if(key.startsWith("evidence_fact_"))delete next[key];
    change({...next,[factId]:value,evidence_model:undefined});
  };
  async function getFields(){
    if(!facts||!defs[facts])return;
    setReading(true);setError("");
    try{
      const check=await previewMetric(profile,{...defs[facts],id:facts});
      if(check.mock||check.error||check.requiresLLM||!check.result_schema)throw Error("无法取得真实公开事实结果");
      const result=check.result_schema as unknown as {rowSets?:Record<string,Record<string,Field>>;
        composableColumns?:Record<string,string[]>;compositionCoverage?:Record<string,string>};
      const good=Object.fromEntries(Object.entries(result.composableColumns??{}).flatMap(([key,cols])=>{
        const group=result.rowSets?.[key];
        if(!group||result.compositionCoverage?.[key]!=="complete")return [];
        const fields=Object.fromEntries(Object.entries(group).filter(([name])=>cols.includes(name)));
        if(Object.values(fields).filter(s=>s.group).length!==factNames(evidenceMode).length)return [];
        return [[key,fields]];
      }));
      if(!Object.keys(good).length)throw Error("没有完整且同粒度的公开事实行集，不能把部分结果当成确定性证据");
      setSets(good);
    }catch(e){setError(humanError(e))}
    finally {setReading(false)}
  }
  if (history&&!latest.length&&!source) return null;
  return <fieldset className="metric-param" disabled={busy||reading} aria-label="辅助资料绑定">
    <legend>{history?"已留存的历史资料":"资料与事实分别选择"}</legend>
    <label>绑定的辅助资料 <select aria-label="绑定的辅助资料" value={source} onChange={e=>changeSource(e.target.value)}>
      <option value="">{history?"继续用原方式":"请选择资料"}</option>
      {source&&!latest.some(x=>x.id===source)&&<option value={source}>原资料未接入（选择新版）</option>}
      {latest.map(item=><option key={item.id} value={item.id}>{item.title} · {all?.schemas[item.mode]?.title}</option>)}
    </select></label>
    {!!source&&<label> 固定资料版本 <select aria-label="固定资料版本" value={String(draft[versionKey]??"")} onChange={e=>
      change({...draft,[versionKey]:e.target.value?Number(e.target.value):undefined})}>
      <option value="">本次运行的最新版本</option>
      {!!draft[versionKey]&&!sources.some(x=>x.id===source&&x.version===Number(draft[versionKey]))&&
        <option value={String(draft[versionKey])}>指定版本不可用</option>}
      {sources.filter(item=>item.id===source).map(item=><option key={item.version} value={item.version}>v{item.version} · {item.rowCount} 行</option>)}
    </select></label>}
    {!history&&!latest.length&&!error&&<p>先到「数据源 → 同方案辅助资料」登记本方案的资料版本</p>}
    {!history&&["classification","review"].includes(evidenceMode)&&<>
      <p>事实列使用该指标的完整粒度。未匹配键保持空白，不按表格行号推断或补零。</p>
      <label>已保存事实指标 <select aria-label="已保存事实指标" value={facts} onChange={e=>chooseFacts(e.target.value)}>
        <option value="">仅展示辅助资料</option>{Object.entries(defs).filter(([key])=>key!==id).map(([key,m])=>
          <option key={key} value={key}>{String(m.title??key)} ({key})</option>)}
      </select></label>
      {!!facts&&<><button type="button" onClick={()=>void getFields()}>读取真实公开事实行集</button>
        <label>事实行集 <select aria-label="事实行集" value={selectedSet} onChange={e=>{
          const next={...draft};for(const k of Object.keys(next))if(k.startsWith("evidence_fact_")&&k!==factId)delete next[k];
          change({...next,evidence_fact_rows:e.target.value});
        }}><option value="">请选择</option>{supplied(selectedSet,Object.keys(sets)).map(key=><option key={key}>{key}</option>)}</select></label>
        {!!selectedSet&&[...factNames(evidenceMode),...Object.keys(measureLabels)].map(key=>{
          const control="evidence_fact_"+key;
          const label=all?.schemas[evidenceMode]?.fields[key]??measureLabels[key as keyof typeof measureLabels]??key;
          const candidates=Object.entries(fields).filter(([,meta])=>factNames(evidenceMode).includes(key)
            ? meta.group&&["string","scalar"].includes(meta.type??"") : ["number","integer"].includes(meta.type??"")).map(([field])=>field);
          return <label key={control} style={{display:"block"}}>{label}对应事实列 <select aria-label={`${label}对应事实列`}
            value={str(draft[control])} onChange={e=>change({...draft,[control]:e.target.value})}>
            <option value="">请选择</option>{supplied(str(draft[control]),candidates).map(k=><option key={k} value={k}>{k}{fields[k]?.unit?` · ${fields[k].unit}`:""}</option>)}
          </select></label>;
        })}
        {evidenceMode==="review"&&<label><input type="checkbox" checked={draft.evidence_model===true} onChange={e=>
          change({...draft,evidence_model:e.target.checked})}/>正式生成时请求模型提供单独的待核建议（只发送选定数字，不发送辅助资料文本）</label>}
      </>}
    </>}
    {error&&<p role="alert">{error}</p>}
  </fieldset>;
}
