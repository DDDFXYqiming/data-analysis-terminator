import {useEffect, useRef, useState} from "react";
import {Alert, Button, Checkbox, Input, Space, Spin} from "antd";
import {humanError} from "../api";
import ReadingOrderEvidence, {type EvidenceSession, type OrderAnchor} from "./ReadingOrderEvidence";
import type {ProfileDetail} from "../api";
import {rowChildrenOf} from "../blockRows";
import type {Section} from "../types";
import type {components} from "../api-types.gen";

type Check=components["schemas"]["DeliveryCheck"];
type Receipt=components["schemas"]["DeliveryReceipt"];
type Wire=components["schemas"]["DeliveryState"];
type Delivery=Wire & {items:Check[];decisions:Record<string,string>;files:Receipt[]};
type Action=components["schemas"]["DeliveryDecision"]["action"];

export type DeliveryLocation = {
  draft: string;
  profile: string;
  item: string;
  basis: string;
  showResolved: boolean;
  target: "statement" | "source";
  patch: components["schemas"]["DeliveryPatch"];
};

export function deliveryAnchor(location:DeliveryLocation,sections:Section[]) {
  const {patch}=location;
  if(location.target==="source"){
    // The generated archive rollover uses this canonical, typed summary. A
    // same-looking note or another metric is never a substitute for it.
    const section=sections.find(s=>s.id==="live_stats");
    const matches=section?.blocks.filter(b=>b.type==="template" && b.metric===patch.metric &&
      typeof b.config.text==="string" && b.config.text.startsWith("本期投诉率") && b.config.text.includes("{shown}"))??[];
    if(!section || matches.length!==1 || !patch.metric)return null;
    return {section:section.id,outer:matches[0],nested:[] as number[],quote:""};
  }
  const section=sections.find(s=>s.id===patch.section);
  if(!section || !patch.block.length || patch.block.some(n=>!Number.isInteger(n)||n<0))return null;
  const outer=section.blocks[patch.block[0]];
  let current=outer;
  const nested=patch.block.slice(1);
  for(const index of nested){
    if(!current || current.type!=="row")return null;
    current=rowChildrenOf(current)[index];
  }
  if(!current || !["text","template"].includes(current.type) || current.config.text!==patch.expected)return null;
  return {section:section.id,outer,nested,quote:patch.expected.slice(patch.start,patch.end)};
}

// The archive handoff registers this stable key. Other kinds of profile may
// contain an old provenance field after copying, but are not formal handoffs.
const formalHandoff=(profile:string)=>/^history_[a-f0-9]{16}$/.test(profile);

export async function resolveArchiveDelivery(detail: ProfileDetail, profile: string, signal?: AbortSignal): Promise<string|null> {
  if (detail.name !== profile) throw new Error("收到的是其他方案，请重新读取当前方案");
  if (!formalHandoff(profile))return null;
  const origin=detail.parts.data?.history_origin;
  if (origin == null || origin === "") return null;
  if (typeof origin !== "string" || !/^[a-f0-9]{32}$/.test(origin)) throw new Error("方案的归档关系无效");
  const response=await fetch("/api/report-reviews/"+encodeURIComponent(origin),{signal,cache:"no-store"});
  if(!response.ok)throw new Error("暂时读不到这份方案的来源，请重试");
  const draft:components["schemas"]["ReportReview"]=await response.json();
  if(draft.id!==origin)throw new Error("归档草稿与当前方案不匹配");
  return draft.archive ? draft.id : null;
}

export type ArchiveDeliveryRoute =
  | {kind:"pending"}
  | {kind:"ordinary"}
  | {kind:"archive";draft:string}
  | {kind:"error";message:string};

export function useArchiveDeliveryRoute(detail:ProfileDetail|null,profile:string,enabled:boolean):ArchiveDeliveryRoute {
  const [resolved,setResolved]=useState<{profile:string;detail:ProfileDetail;route:ArchiveDeliveryRoute}>();
  const claim=detail?.parts.data?.history_origin;
  const hasOrigin=formalHandoff(profile) && claim!=null && claim!=="";
  useEffect(()=>{
    setResolved(undefined);
    if(!enabled || !detail || detail.name!==profile || !hasOrigin)return;
    const controller=new AbortController();
    void resolveArchiveDelivery(detail,profile,controller.signal)
      .then(draft=>{if(!controller.signal.aborted)setResolved({profile,detail,route:draft?{kind:"archive",draft}:{kind:"ordinary"}});})
      .catch(e=>{if(!controller.signal.aborted)setResolved({profile,detail,route:{kind:"error",message:humanError(e)}});});
    return ()=>controller.abort();
  },[enabled,profile,detail,hasOrigin]);
  if(!enabled || !detail || detail.name!==profile)return {kind:"pending"};
  if(!hasOrigin)return {kind:"ordinary"};
  return resolved?.profile===profile && resolved.detail===detail ? resolved.route : {kind:"pending"};
}

type ArchivedVersion={job:string;basis:string;profile:string;month:string;created:string;dataset_version:number|null;
  rate:string;files:Receipt[]};
const areaAnchor:OrderAnchor={label:"全区投诉率"};

function ArchivedDeliveries({endpoint,draft,expectedProfile,revision}:{
  endpoint:string;draft:string;expectedProfile?:string;revision?:string;
}) {
  const [listed,setListed]=useState(false);
  const [items,setItems]=useState<ArchivedVersion[]>();
  const [selected,setSelected]=useState<ArchivedVersion>();
  const [session,setSession]=useState<EvidenceSession>();
  const [error,setError]=useState("");
  const [retry,reload]=useState(0);
  const source=useRef<HTMLElement|null>(null);
  useEffect(()=>{
    if(!listed)return;
    const controller=new AbortController();
    setError("");
    void fetch(endpoint+"/versions",{cache:"no-store",signal:controller.signal}).then(async r=>{
      if(!r.ok)throw new Error(await r.text());
      const rows:ArchivedVersion[]=await r.json();
      if(!controller.signal.aborted)setItems(rows.filter(x=>!expectedProfile||x.profile===expectedProfile));
    }).catch(e=>{
      if(!controller.signal.aborted){setItems(undefined);setSelected(undefined);setSession(undefined);setError(humanError(e));}
    });
    return ()=>controller.abort();
  },[listed,endpoint,expectedProfile,revision,retry]);
  const fileURL=(job:string,id:string)=>endpoint+"/jobs/"+encodeURIComponent(job)+"/files/"+encodeURIComponent(id);
  return <section aria-label="归档交付版本">
    <Button aria-expanded={listed} onClick={()=>{setListed(!listed);setSelected(undefined);setSession(undefined);}}>
      {listed?"收起历史交付版本":"查看历史交付版本"}
    </Button>
    {listed&&<>
      {error&&<Alert title={error} type="warning" action={<Button onClick={()=>reload(n=>n+1)}>重试</Button>}/>}
      {!items&&!error&&<Spin aria-label="正在读取历史交付版本"/>}
      {items?.length===0&&<p>暂无可打开的归档交付版本。</p>}
      {items?.map((item,index)=>{
        const suffix=item.dataset_version===null?"":" · 数据第 "+item.dataset_version+" 版";
        const heading=item.month+suffix+" · 第 "+(items.length-index)+" 份";
        return <div key={item.job}><Button type="link" aria-pressed={selected?.job===item.job}
          onClick={()=>{setSelected(item);setSession(undefined);}}>打开 {heading}</Button>
          {selected?.job===item.job&&<section aria-label={heading+" 归档成品"}>
            <h5>{heading} 归档成品</h5>
            <p>{item.rate?"全区投诉率 ":"此交付未留存完整可核对数字。 "}
              <Button type="link" ref={node=>{source.current=node;}} onClick={()=>{
                setSession({draft,profile:item.profile,datasetVersion:item.dataset_version??0,
                            archive:{job:item.job,basis:item.basis}});
              }}>{item.rate?item.rate+"% · 查看依据":"查看归档依据"}</Button>
            </p>
            <Space wrap>{item.files.map(f=><a key={f.id} href={fileURL(item.job,f.id)} download={f.label}>下载 {f.kind.toUpperCase()} · {f.label}</a>)}</Space>
            {item.files.find(f=>f.kind==="html")&&<iframe title={heading+" 成品预览"} sandbox="allow-scripts"
              src={fileURL(item.job,item.files.find(f=>f.kind==="html")!.id)+"?inline=true"} style={{width:"100%",height:520}}/>}
          </section>}
        </div>;
      })}
    </>}
    {session&&<ReadingOrderEvidence key={session.archive?.job} session={session} target={areaAnchor}
      close={()=>{setSession(undefined);requestAnimationFrame(()=>source.current?.focus());}}/>}
  </section>;
}

export default function ReadingDeliveryChecks({draft,close,closeLabel="返回本期变化",expectedProfile,initialItem,initialShowResolved=false,onLocate,onOpenCheckedBatch}:{
  draft:string;close:()=>void;closeLabel?:string;expectedProfile?:string;
  initialItem?:string; initialShowResolved?:boolean; onLocate?:(target:DeliveryLocation)=>void; onOpenCheckedBatch?:()=>void;
}) {
  const endpoint="/api/report-reviews/"+encodeURIComponent(draft)+"/delivery-check";
  const [value,setValue]=useState<Delivery>();
  const [error,setError]=useState("");
  const [busy,setBusy]=useState(false);
  const [showDone,setShowDone]=useState(initialShowResolved);
  const [selected,setSelected]=useState<string|undefined>(initialItem);
  const [note,setNote]=useState("");
  const [preview,setPreview]=useState<Receipt>();
  const heading=useRef<HTMLHeadingElement>(null);
  const detail=useRef<HTMLHeadingElement>(null);
  const buttons=useRef<Record<string,HTMLElement|null>>({});
  const generation=useRef(0);
  const active=useRef<AbortController|null>(null);
  async function request(path="",method="GET",extra:Record<string,string>={}) {
    const sequence=++generation.current;
    active.current?.abort();
    const controller=new AbortController();
    active.current=controller;
    if(method!=="GET")setBusy(true);
    setError("");
    try {
      const response=await fetch(endpoint+path,{method,cache:"no-store",signal:controller.signal,
        ...(method==="GET"?{}:{headers:{"Content-Type":"application/json"},body:JSON.stringify({basis:value?.basis,...extra})})});
      if(!response.ok)throw new Error(await response.text());
      const wire:Wire=await response.json();
      if(expectedProfile && wire.profile!==expectedProfile){
        if(sequence===generation.current){setValue(undefined);setPreview(undefined);}
        throw new Error("正式版本不属于当前方案。请返回核对后重试");
      }
      const next:Delivery={...wire,items:wire.items??[],decisions:wire.decisions??{},files:wire.files??[]};
      if(sequence!==generation.current)return;
      setValue(next);
      if(next.status!=="checked")setPreview(undefined);
    } catch(e) {
      if(!controller.signal.aborted && sequence===generation.current)setError(humanError(e));
    } finally {if(sequence===generation.current)setBusy(false);}
  }
  useEffect(()=>{
    heading.current?.focus();void request();
    return ()=>{generation.current++;active.current?.abort();};
  // The endpoint changes only when switching to a different archive draft.
  // eslint-disable-next-line react-hooks/exhaustive-deps
  },[endpoint,expectedProfile]);
  useEffect(()=>{
    if(value?.status!=="running"||busy)return;
    const timer=window.setTimeout(()=>void request(),450);
    return ()=>window.clearTimeout(timer);
  // eslint-disable-next-line react-hooks/exhaustive-deps
  },[value,busy]);
  const pending=(value?.items??[]).filter(x=>!(x.id in (value?.decisions??{})));
  const disclosed=(value?.items??[]).filter(x=>x.disclosure&&value?.decisions[x.id]==="disclose");
  const current=value?.items.find(x=>x.id===selected);
  useEffect(()=>{if(current)detail.current?.focus();},[current?.id]);
  function select(item:Check){setSelected(item.id);setNote("");}
  function back(){
    const target=selected;
    setSelected(undefined);setNote("");
    window.requestAnimationFrame(()=>{if(target && buttons.current[target])buttons.current[target]?.focus();else heading.current?.focus();});
  }
  async function decide(action:Action){
    if(!current)return;
    await request("/items/"+current.id,"PUT",{action,note});
    back();
  }
  async function locate(target:DeliveryLocation["target"]){
    if(!value || !current?.patch || !onLocate) return;
    const sequence=++generation.current;
    active.current?.abort();
    const controller=new AbortController();
    active.current=controller;
    setBusy(true);setError("");
    try {
      const response=await fetch(endpoint,{cache:"no-store",signal:controller.signal});
      if(!response.ok)throw new Error(await response.text());
      if(sequence!==generation.current)return;
      const checked:Wire=await response.json();
      const fresh=checked.items?.find(item=>item.id===current.id);
      if(sequence!==generation.current)return;
      if(checked.profile!==value.profile || checked.basis!==value.basis || !fresh?.patch){
        setValue(checked.profile===value.profile?{...checked,items:checked.items??[],decisions:checked.decisions??{},files:checked.files??[]}:undefined);
        setPreview(undefined);
        throw new Error("正式稿已变化，请重新检查后再定位");
      }
      onLocate({draft,profile:value.profile,item:current.id,basis:value.basis,showResolved:showDone,patch:fresh.patch,target});
    }catch(e){
      if(!controller.signal.aborted&&sequence===generation.current)setError(humanError(e));
    }finally{
      if(sequence===generation.current)setBusy(false);
    }
  }
  const download=(file:Receipt)=>endpoint+"/jobs/"+value?.job+"/files/"+file.id;
  const label={needs_check:"尚未检查",listed:"处理后仍须复查",running:"正在复查并生成",checked:"已复查 · 可预览与导出",error:"复查未完成",cancelled:"复查已取消",outdated:"正式稿或来源已变化，需重新检查"} as const;
  return <section className="reading-advice-list" aria-label="正式交付检查">
    <h4 tabIndex={-1} ref={heading}>正式交付检查 {value?.month}</h4>
    <Space wrap><Button onClick={close}>{closeLabel}</Button><Button onClick={()=>void request()} disabled={busy}>刷新检查状态</Button></Space>
    <ArchivedDeliveries key={draft+":"+expectedProfile} endpoint={endpoint} draft={draft} expectedProfile={expectedProfile}
      revision={value?.status==="checked"?value.job:undefined}/>
    {error&&<Alert showIcon type="error" title={error}/>}
    {!value&&!error&&<Spin/>}
    {value&&<>
      <p role="status">{label[value.status]} · {pending.filter(i=>i.kind==="required").length} 项必须处理 · {pending.filter(i=>i.kind==="suggested").length} 项建议复核 · {disclosed.length} 项无法验证</p>
      {(value.error||value.status==="outdated")&&<Alert showIcon title={value.error||label.outdated} type="warning"/>}
      {["needs_check","outdated"].includes(value.status)&&<Button type="primary" disabled={busy} onClick={()=>void request("","POST")}>检查正式稿</Button>}
      {value.status==="running"&&<Button disabled={busy} onClick={()=>void request("/jobs/"+value.job,"DELETE")}>取消复查</Button>}
      {["listed","error","cancelled","checked"].includes(value.status)&&<>
        <p>处理仅修改这份交付稿，不改五月归档或其他方案。最终复查与下载只使用同一次固定的正文和真实数据。</p>
        {!current&&<>
          <Space wrap><Checkbox checked={showDone} onChange={e=>setShowDone(e.target.checked)}>显示已处理</Checkbox>
            <Button disabled={!pending.length||busy} onClick={()=>select(pending[0])}>处理下一项</Button></Space>
          {(["required","suggested"] as const).map(kind=><section key={kind} aria-label={kind==="required"?"必须处理":"建议复核"}>
            <h5>{kind==="required"?"必须处理":"建议复核"}</h5><ul>
              {value.items.filter(x=>x.kind===kind&&(showDone||!(x.id in value.decisions))).map(x=><li key={x.id}>
                <Button type="link" ref={node=>{buttons.current[x.id]=node;}} onClick={()=>select(x)}>{x.title}</Button>
                <span>{x.location} {x.id in value.decisions?(x.disclosure?"已处理 · 无法验证":"已处理"):"待处理"}</span>
              </li>)}
            </ul>
          </section>)}
        </>}
        {current&&<section aria-label="检查问题详情">
          <h5 tabIndex={-1} ref={detail}>{current.title}</h5><p>{current.location}</p><p>{current.detail}</p>
          {current.reference&&<details><summary>查看依据</summary><p>{current.reference}</p>
            {onLocate&&current.patch?.metric&&<Button disabled={busy} onClick={()=>void locate("source")}>在画布定位依据</Button>}
          </details>}
          {current.patch&&<details open><summary>定位正文变化</summary>
            {onLocate&&<Button disabled={busy} onClick={()=>void locate("statement")}>在画布定位原句</Button>}
            <p>{current.patch.expected}</p>
            <p>替换“{current.patch.expected.slice(current.patch.start,current.patch.end)}” → {current.patch.metric?"引用本期实际投诉率":current.patch.replacement}</p>
          </details>}
          {current.kind==="suggested"&&<Input.TextArea aria-label="经办人复核说明" value={note} maxLength={800} onChange={e=>setNote(e.target.value)} />}
          <Space wrap>
            <Button onClick={back}>返回清单</Button>
            {current.patch&&!current.disclosure&&<Button disabled={busy} type="primary" onClick={()=>void decide("apply")}>
              {current.patch.metric?"引用本期投诉率":"按核对结果更正"}
            </Button>}
            {current.disclosure&&<Button disabled={busy} onClick={()=>void decide("disclose")}>披露缺失，仍无法验证</Button>}
            {current.kind==="suggested"&&<Button disabled={busy||!note.trim()} onClick={()=>void decide("retain")}>保留意见并记录说明</Button>}
            {current.id in value.decisions&&<Button disabled={busy} onClick={()=>void decide("undo")}>撤销处理</Button>}
          </Space>
        </section>}
        {value.status!=="checked"&&!pending.length&&!current&&<Button type="primary" disabled={busy} onClick={()=>void request("/verify","POST")}>复查报告</Button>}
        {value.status==="checked"&&<section aria-label="预览与导出">
          <h5>预览与导出 · {value.month}</h5>
          <p>此回执只对应当前交付版本。不附原始订单附件。</p>
          <Space wrap>
            <Button disabled={busy} onClick={()=>void request("/verify","POST")}>文件异常时重新复查</Button>
            {onOpenCheckedBatch&&value.files.length>0&&<Button disabled={busy} onClick={onOpenCheckedBatch}>批量报告</Button>}
          </Space>
          {onOpenCheckedBatch&&<p>批量报告按本期已复查数据和各接收人的实际授权重新计算，不附此稿原文或附件。</p>}
          <Space wrap>{value.files.map(f=><span key={f.id}>
            {f.kind==="html"&&<Button type="link" onClick={()=>setPreview(f)}>打开成品预览</Button>}
            <a href={download(f)} download={f.label}>下载 {f.kind.toUpperCase()} · {f.label}</a>
          </span>)}</Space>
          {preview&&<><Button onClick={()=>setPreview(undefined)}>关闭成品预览</Button>
            <iframe title={value.month+" 正式交付成品"} sandbox="allow-scripts" src={download(preview)+"?inline=true"} style={{width:"100%",height:520}} />
          </>}
        </section>}
      </>}
    </>}
  </section>;
}
