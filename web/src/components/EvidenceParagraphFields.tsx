import { useId } from "react";
import { Input } from "antd";
import type { Block } from "../types";

const keys = ["rows", "title", "object_keys", "group_key", "rank_by", "direction", "top", "include_ties", "selection",
  "paragraph_text", "zero_text", "lead_text", "tail_text", "missing_text", "empty_text", "filtered_text",
  "unusable_text", "when_missing", "when_empty"] as const;

const instructions = [
  ["paragraph_text", "每条对象说明", "{row.实际字段}位列第{layout.rank}，数量{row.实际数值}"],
  ["zero_text", "真实零值说明（可选）", "{row.实际字段}的记录为{row.实际数值}，不是缺项"],
  ["lead_text", "逐项前导语（可选）", "本组在当前实际返回中列出{layout.shown}项"],
  ["tail_text", "逐项收束语（可选）", "本次比较{layout.ranked}行，上游指标记录数{source.total}"],
  ["missing_text", "缺失来源或源不完整说明（可选）", "来源未到，不引用历史结果"],
  ["empty_text", "来源真实空集说明（可选）", "明确没有源数据行，不当成真零"],
  ["filtered_text", "筛选后为空说明（可选）", "有数据，但未命中筛选"],
  ["unusable_text", "排序量或对象键不可靠说明（可选）", "缺键、重键或无效排序量见核对"],
] as const;

export function EvidenceParagraphFields({ block, update }: { block: Block; update: (patch: Record<string, unknown>) => void }) {
  const cfg=block.config;
  const rid=useId(),fid=useId();
  const raw=block.data || {};
  const rowset=String(cfg.rows ?? "");
  const available=Object.entries(raw).filter(([key,value])=>!key.startsWith("_") && Array.isArray(value) &&
    value.some(row=>row && typeof row==="object" && !Array.isArray(row))).map(([key])=>key);
  const rows=Array.isArray(raw[rowset]) ? (raw[rowset] as Record<string,unknown>[]).slice(0,30) : [];
  const fieldNames=[...new Set(rows.flatMap(row=>row && typeof row==="object" ?
    Object.keys(row).filter(key=>!key.startsWith("_")) : []))].sort();
  const selection=cfg.selection as { key: string; op: string; value: string|number } | undefined;
  const field=(name:string,label:string,list=undefined as string|undefined) => <label style={{display:"block"}}>
    {label} <Input size="small" aria-label={label} list={list} value={String(cfg[name] ?? "")}
      onChange={e=>update({[name]:e.target.value})}/>
  </label>;
  return <fieldset>
    <legend>逐项说明规则</legend>
    <datalist id={rid}>{available.map(k=><option key={k} value={k}/>)}</datalist>
    <datalist id={fid}>{fieldNames.map(k=><option key={k} value={k}/>)}</datalist>
    {field("title","逐项说明标题")}
    {field("rows","说明结果行集",rid)}
    <label style={{display:"block"}}>稳定对象键（用逗号分隔）<Input size="small"
      aria-label="说明稳定对象键" list={fid} defaultValue={Array.isArray(cfg.object_keys) ? cfg.object_keys.join(",") : ""}
      onBlur={e=>update({object_keys:e.target.value.split(/[,，]/).map(k=>k.trim()).filter(Boolean)})}/></label>
    {field("group_key","说明分组字段（可选）",fid)}
    {field("rank_by","说明排序量",fid)}
    <label>排序方向 <select aria-label="说明排序方向" value={String(cfg.direction ?? "desc")}
      onChange={e=>update({direction:e.target.value})}>
      <option value="desc">从高到低</option><option value="asc">从低到高</option>
    </select></label>
    <label>每组前 N <Input type="number" size="small" aria-label="说明每组前 N" min={1} max={20}
      value={Number(cfg.top ?? 3)} onChange={e=>update({top:Number(e.target.value)})}/></label>
    <label><input type="checkbox" aria-label="说明保留边界并列" checked={cfg.include_ties!==false}
      onChange={e=>update({include_ties:e.target.checked})}/>保留边界并列</label>
    <div>
      <label><input type="checkbox" aria-label="说明启用筛选" checked={Boolean(selection)} onChange={e=>
        update({selection:e.target.checked ? {key:"",op:"gt",value:0} : undefined})}/>启用筛选</label>
      {selection && <>
        <label>筛选字段 <Input size="small" aria-label="说明筛选字段" list={fid} value={selection.key}
          onChange={e=>update({selection:{...selection,key:e.target.value}})}/></label>
        <label>筛选关系 <select aria-label="说明筛选关系" value={selection.op}
          onChange={e=>update({selection:{...selection,op:e.target.value,value:e.target.value==="contains"?"":0}})}>
          <option value="gt">大于</option><option value="gte">大于等于</option><option value="lt">小于</option>
          <option value="lte">小于等于</option><option value="contains">包含文字</option>
        </select></label>
        <label>筛选值 <Input size="small" aria-label="说明筛选值" value={String(selection.value)}
          onChange={e=>update({selection:{...selection,value:e.target.value}})}/></label>
      </>}
    </div>
    <p className="muted">每一项是独立段落。用 {"{row.字段}"} 取当前对象，{"{layout.rank}"} 取组内名次，
      {"{layout.shown}"} 是展示项数，{"{source.total}"} 仅在该指标返回该数值时可用。不写图表号或跨指标占位。</p>
    {instructions.map(([key,label,hint])=><label key={key} style={{display:"block"}}>{label}
      <Input aria-label={label} placeholder={hint} size="small" maxLength={800} value={String(cfg[key] ?? "")}
        onChange={e=>update({[key]:e.target.value})}/></label>)}
    {([["when_missing","来源缺失或不可靠时"],["when_empty","明确没有可列对象时"]] as const).map(([key,label])=>
      <label key={key} style={{display:"block"}}>{label} <select aria-label={label} value={String(cfg[key] ?? "explain")}
        onChange={e=>update({[key]:e.target.value})}>
        <option value="explain">输出缺项说明</option><option value="hide">不输出此块</option><option value="block">阻断生成</option>
      </select></label>)}
  </fieldset>;
}

export function EvidenceParagraphBlock({block}: {block:Block}) {
  const result=block.data?._evidenceParagraphs as {signature?:unknown[];paragraphs?:string[];notes?:string[];fallback?:string}|undefined;
  const signature=keys.map(key=>block.config[key] ?? null);
  if (!result || JSON.stringify(result.signature)!==JSON.stringify(signature))
    return <p className="template-text">请保存当前规则，并取真实数据后预览逐项段落。</p>;
  return <div className="template-text" aria-label="逐项说明预览">
    {!!result.paragraphs?.length && typeof block.config.title==="string" && block.config.title && <strong>{block.config.title}</strong>}
    {result.paragraphs?.map((text,i)=><p key={i}>{text}</p>)}
    {result.fallback && <p role="status">{result.fallback}</p>}
    {result.notes?.map((text,i)=><p className="muted" key={i}>{text}</p>)}
  </div>;
}
