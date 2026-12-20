import { Checkbox, Input, InputNumber } from "antd";
import type { LedgerSheet } from "../api";

type Directory = {group?:string; order?:number; note?:string; hidden?:boolean};

type Intro={title?:string;notes?:string[]};

export default function LedgerBusinessFields({sheet,disabled,onChange,onIntro}:{
  sheet:LedgerSheet; disabled:boolean; onChange:(value:Directory)=>void; onIntro:(value:Intro)=>void;
}) {
  const raw=sheet.options.business_directory;
  const value = raw && typeof raw==="object" ? raw as Directory : {};
  const patch=(delta:Partial<Directory>)=>onChange(Object.fromEntries(
    Object.entries({...value,...delta}).filter(([,v])=>v!==undefined && v!=="")) as Directory);
  const intro=sheet.options.worksheet_intro as Intro | undefined;
  const introOK=!["compose","nested","group_by","table_display"].some(k=>k in sheet.options);
  return <details className="ledger-cols-head">
    <summary>业务目录设置</summary>
    <label>章组 <Input size="small" aria-label="目录章组" maxLength={100} value={value.group??""}
      disabled={disabled} onChange={e=>patch({group:e.target.value})}/></label>
    <label>业务顺序 <InputNumber size="small" aria-label="目录业务顺序" min={1} max={1000} precision={0}
      value={value.order??null} disabled={disabled} onChange={v=>patch({order:v??undefined})}/></label>
    <label>使用说明 <Input size="small" aria-label="目录使用说明" maxLength={240} value={value.note??""}
      disabled={disabled} onChange={e=>patch({note:e.target.value})}/></label>
    <Checkbox checked={value.hidden===true} disabled={disabled} onChange={e=>patch({hidden:e.target.checked})}>
      在业务工作簿隐藏中间表（仍保留公式引用）
    </Checkbox>
    <p>需先在正文输出设置启用业务目录；顺序不改工作表物理位置。</p>
    {(introOK || !!intro) && <>
      <label>表内标题 <Input size="small" aria-label="工作表表内标题" maxLength={120}
        disabled={disabled} value={intro?.title??""} onChange={e=>onIntro({...intro,title:e.target.value})}/></label>
      {[0,1].map(i=><label key={i}>表内说明 {i+1} <Input size="small" aria-label={`工作表表内说明 ${i+1}`}
        maxLength={240} disabled={disabled} value={intro?.notes?.[i]??""}
        onChange={e=>onIntro({...intro,notes:[0,1].map(n=>n===i?e.target.value:intro?.notes?.[n]??"")})}/></label>)}
      <p>表内标题与说明是普通文字，写在列名之前；业务目录定位到真正的列名行。仅用于普通独立表。</p>
    </>}
  </details>;
}
