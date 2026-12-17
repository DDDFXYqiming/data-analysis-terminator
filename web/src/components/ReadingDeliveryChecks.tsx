import {useEffect, useRef, useState} from "react";
import {Alert, Button, Checkbox, Input, Space, Spin} from "antd";
import {humanError} from "../api";
import type {components} from "../api-types.gen";

type Check=components["schemas"]["DeliveryCheck"];
type Receipt=components["schemas"]["DeliveryReceipt"];
type Wire=components["schemas"]["DeliveryState"];
type Delivery=Wire & {items:Check[];decisions:Record<string,string>;files:Receipt[]};
type Action=components["schemas"]["DeliveryDecision"]["action"];

export default function ReadingDeliveryChecks({draft,close}:{draft:string;close:()=>void}) {
  const endpoint="/api/report-reviews/"+encodeURIComponent(draft)+"/delivery-check";
  const [value,setValue]=useState<Delivery>();
  const [error,setError]=useState("");
  const [busy,setBusy]=useState(false);
  const [showDone,setShowDone]=useState(false);
  const [selected,setSelected]=useState<string>();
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
  },[endpoint]);
  useEffect(()=>{
    if(value?.status!=="running"||busy)return;
    const timer=window.setTimeout(()=>void request(),450);
    return ()=>window.clearTimeout(timer);
  // eslint-disable-next-line react-hooks/exhaustive-deps
  },[value,busy]);
  useEffect(()=>{if(selected)detail.current?.focus();},[selected]);
  const pending=(value?.items??[]).filter(x=>!(x.id in (value?.decisions??{})));
  const disclosed=(value?.items??[]).filter(x=>x.disclosure&&value?.decisions[x.id]==="disclose");
  const current=value?.items.find(x=>x.id===selected);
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
  const download=(file:Receipt)=>endpoint+"/jobs/"+value?.job+"/files/"+file.id;
  const label={needs_check:"尚未检查",listed:"处理后仍须复查",running:"正在复查并生成",checked:"已复查 · 可预览与导出",error:"复查未完成",cancelled:"复查已取消",outdated:"正式稿或来源已变化，需重新检查"} as const;
  return <section className="reading-advice-list" aria-label="正式交付检查">
    <h4 tabIndex={-1} ref={heading}>正式交付检查 {value?.month}</h4>
    <Space wrap><Button onClick={close}>返回本期变化</Button><Button onClick={()=>void request()} disabled={busy}>刷新检查状态</Button></Space>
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
          {current.reference&&<details><summary>查看依据</summary><p>{current.reference}</p></details>}
          {current.patch&&<details open><summary>定位正文变化</summary>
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
          <Button disabled={busy} onClick={()=>void request("/verify","POST")}>文件异常时重新复查</Button>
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
