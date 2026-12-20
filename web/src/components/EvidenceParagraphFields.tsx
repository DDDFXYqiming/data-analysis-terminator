import { useId, useState } from "react";
import { Alert, Button, Input } from "antd";
import type { Block } from "../types";

const keys = ["rows", "title", "object_keys", "group_key", "rank_by", "direction", "top", "include_ties", "selection",
  "paragraph_text", "zero_text", "lead_text", "tail_text", "missing_text", "empty_text", "filtered_text",
  "unusable_text", "when_missing", "when_empty", "evidence_state_field", "evidence_ready_state", "prior_field",
  "base_field", "minimum_base", "phase_text", "phase_action", "model_fields", "model_direction_field",
  "model_scope_fields", "model_reviews", "aux_evidence_metric", "aux_evidence_keys", "aux_evidence_fields"] as const;

export type EvidenceReviewContext={ profile:string; section:string; index:number; disabled:boolean };
type Candidate={subject:string; basis:string; slot:string; confirmed:boolean; text:string};
type EvidencePreview={signature?:unknown[]; paragraphs?:string[]; notes?:string[]; fallback?:string; modelCandidates?:Candidate[]};

const phases = [["unconnected","依据未接入或未确认"],["no_prior","没有可比前期"],["low_base","有效分母不足"]] as const;

function ParagraphModelReview({ rows, context }: { rows: Candidate[]; context?: EvidenceReviewContext }) {
  const [selected,setSelected]=useState("");
  const [proposal,setProposal]=useState<{source:string; basis:string; ticket:string; hypothesis:string}>();
  const [busy,setBusy]=useState(false);
  const [error,setError]=useState("");
  const item=rows.find(row=>row.subject===selected);
  const pending=item && proposal?.source===item.subject && proposal.basis===item.basis ? proposal : undefined;
  const run=async (action:"retry"|"confirm")=>{
    if (!item || !context || context.disabled || busy || (action==="confirm" && !pending)) return;
    setBusy(true);setError("");
    try {
      const reply=await fetch(`/api/profiles/${encodeURIComponent(context.profile)}/evidence-paragraph-review`,{
        method:"POST",headers:{"Content-Type":"application/json"},
        body:JSON.stringify({section:context.section,index:context.index,subject:item.subject,basis:item.basis,
          action, ...(pending && action==="confirm" ? {proposal:pending.ticket} : {})}),
      });
      const result=await reply.json();
      if (!reply.ok) throw new Error(typeof result.detail==="string"?result.detail:"暂不能核对本段的模型结果");
      if (action==="retry" && result.state==="review" && typeof result.proposal==="string" && typeof result.hypothesis==="string")
        setProposal({source:item.subject,basis:item.basis,ticket:result.proposal,hypothesis:result.hypothesis});
      else if (action==="confirm" && result.state==="confirmed") window.location.reload();
      else throw new Error("模型核对没有返回明确状态");
    } catch(e) { setError(e instanceof Error?e.message:"本段核对失败"); if(action==="retry") setProposal(undefined); }
    finally {setBusy(false);}
  };
  return <fieldset>
    <legend>单段模型解释与人工确认</legend>
    <p className="muted">仅把已公开的选定数值交给模型。先核对象、必需事实和方向，解释仍是假设，不代替事实。</p>
    {(context?.disabled || !rows.length) && <p role="status">先保存逐项规则并获取当前真实数据；缺来源、无前期或低分母不提交模型。</p>}
    <label>选择要核对的段落<select aria-label="待核对模型段" value={item?.subject ?? ""}
      disabled={context?.disabled || busy || !rows.length}
      onChange={e=>{setSelected(e.target.value);setProposal(undefined);setError("");}}>
      <option value="">请选择当前对象段</option>
      {rows.map(r=><option key={r.subject} value={r.subject}>{r.slot.replace("evidence:","第 ")} 段 · {r.confirmed?"已人工确认":"未确认"}</option>)}
    </select></label>
    {item&&<p>{item.text}</p>}
    <Button size="small" disabled={!context || context.disabled || !item} loading={busy} onClick={()=>void run("retry")}>重试所选段</Button>
    {pending&&<div>
      <p role="status">结构检查通过，还不能自动判断解释的语义或原因</p>
      <p>{pending.hypothesis}</p>
      <Button size="small" disabled={context?.disabled || busy} onClick={()=>void run("confirm")}>人工确认本段假设</Button>
    </div>}
    {error&&<Alert type="warning" showIcon title={error}/>}
  </fieldset>;
}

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

export function EvidenceParagraphFields({ block, update, review, reviewMetrics=[] }: {
  block: Block; update: (patch: Record<string, unknown>) => void; review?: EvidenceReviewContext;
  reviewMetrics?: string[];
}) {
  const cfg=block.config;
  const rid=useId(),fid=useId(),aid=useId();
  const raw=block.data || {};
  const rowset=String(cfg.rows ?? "");
  const available=Object.entries(raw).filter(([key,value])=>!key.startsWith("_") && Array.isArray(value) &&
    value.some(row=>row && typeof row==="object" && !Array.isArray(row))).map(([key])=>key);
  const rows=Array.isArray(raw[rowset]) ? (raw[rowset] as Record<string,unknown>[]).slice(0,30) : [];
  const fieldNames=[...new Set(rows.flatMap(row=>row && typeof row==="object" ?
    Object.keys(row).filter(key=>!key.startsWith("_")) : []))].sort();
  const result=block.data?._evidenceParagraphs as EvidencePreview|undefined;
  const verified=block.sample!==true&&JSON.stringify(result?.signature)===JSON.stringify(keys.map(k=>cfg[k]??null));
  const phaseText=(cfg.phase_text as Record<string,string>|undefined)??{};
  const phaseAction=(cfg.phase_action as Record<string,string>|undefined)??{};
  const list=(key:string,label:string)=><label style={{display:"block"}}>{label}<Input size="small" aria-label={label}
    key={JSON.stringify(cfg[key]??[])} defaultValue={Array.isArray(cfg[key])?(cfg[key] as string[]).join(","):""} list={fid}
    onBlur={e=>{const next=e.target.value.split(/[,，]/).map(k=>k.trim()).filter(Boolean);
      if(JSON.stringify(next)!==JSON.stringify(cfg[key]??[])) update({[key]:next.length?next:undefined});}}/></label>;
  const selection=cfg.selection as { key: string; op: string; value: string|number } | undefined;
  const field=(name:string,label:string,list=undefined as string|undefined) => <label style={{display:"block"}}>
    {label} <Input size="small" aria-label={label} list={list} value={String(cfg[name] ?? "")}
      onChange={e=>update({[name]:e.target.value})}/>
  </label>;
  return <fieldset>
    <legend>逐项说明规则</legend>
    <datalist id={rid}>{available.map(k=><option key={k} value={k}/>)}</datalist>
    <datalist id={aid}>{reviewMetrics.map(k=><option key={k} value={k}/>)}</datalist>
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
      {"{layout.shown}"} 是展示项数。跨来源先用已有复合键关联结果；可以明确写 {"{figure_no:图题}"} 或 {"{table_ref:表题}"}，
      在“交付去向”调整并确认后会同步。不要把私人描述或其他表的任意字段当事实。</p>
    {instructions.map(([key,label,hint])=><label key={key} style={{display:"block"}}>{label}
      <Input aria-label={label} placeholder={hint} size="small" maxLength={800} value={String(cfg[key] ?? "")}
        onChange={e=>update({[key]:e.target.value})}/></label>)}
    {([["when_missing","来源缺失或不可靠时"],["when_empty","明确没有可列对象时"]] as const).map(([key,label])=>
      <label key={key} style={{display:"block"}}>{label} <select aria-label={label} value={String(cfg[key] ?? "explain")}
        onChange={e=>update({[key]:e.target.value})}>
        <option value="explain">输出缺项说明</option><option value="hide">不输出此块</option><option value="block">阻断生成</option>
      </select></label>)}
    <details>
      <summary>可比期、辅助依据与低分母</summary>
      {field("aux_evidence_metric","已确认的人工研判指标（可选）",aid)}
      {!!cfg.aux_evidence_metric&&<>
        {list("aux_evidence_keys","期间、类型、对象三个字段（按此顺序）")}
        {list("aux_evidence_fields","展示人工列（如 review,source_version）")}
        <p className="muted">用 {"{human.review}"} 写入同期间、同键、当前版本已核定的人工说明。这些文字不交给模型。</p>
      </>}
      {field("evidence_state_field","辅助依据状态字段（可选）",fid)}
      {field("evidence_ready_state","允许使用的确切依据状态")}
      {field("prior_field","前期数值字段（可选）",fid)}
      {field("base_field","有效分母字段（可选）",fid)}
      <label>最小有效分母 <Input size="small" type="number" min={1} aria-label="最小有效分母"
        value={Number(cfg.minimum_base??1)} onChange={e=>update({minimum_base:Number(e.target.value)})}/></label>
      {phases.map(([key,label])=><div key={key}>
        <label>{label} <select aria-label={label} value={phaseAction[key]??"explain"}
          onChange={e=>update({phase_action:{...phaseAction,[key]:e.target.value}})}>
          <option value="explain">输出缺项说明</option><option value="hide">隐藏该段</option><option value="block">阻断生成</option>
        </select></label>
        <Input size="small" aria-label={label+"的替代文字"} maxLength={800} value={phaseText[key]??""}
          onChange={e=>update({phase_text:{...phaseText,[key]:e.target.value}})}/>
      </div>)}
    </details>
    <details>
      <summary>限定模型使用的事实和版本</summary>
      {list("model_fields","模型可用数值列（逗号分隔，可留空）")}
      {list("model_scope_fields","复核时对照的来源版本或期间字段（不提交模型）")}
      {field("model_direction_field","确定性变化量字段（可选）",fid)}
      {Array.isArray(cfg.model_fields)&&cfg.model_fields.length>0&&<ParagraphModelReview
        rows={verified ? result?.modelCandidates??[] : []} context={verified ? review : review && {...review,disabled:true}}/>}
    </details>
  </fieldset>;
}

export function EvidenceParagraphBlock({block}: {block:Block}) {
  const result=block.data?._evidenceParagraphs as EvidencePreview|undefined;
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
