import { useEffect, useRef, useState } from "react";
import { Alert, Button, Checkbox, Space, Spin } from "antd";
import ReadingDeliveryChecks from "./ReadingDeliveryChecks";
import { humanError } from "../api";
import type { components } from "../api-types.gen";

type Impact = components["schemas"]["ArchiveImpactView"];
export type ArchiveImpactItem = components["schemas"]["ArchiveImpactItem"];
type Group = ArchiveImpactItem["group"];
type State = ArchiveImpactItem["state"];
const labels:Record<Group,string> = {
  figures:"数字与表头", judgments:"旧结论复核", scope:"口径变化", missing:"缺少数据",
};
const states:Record<State,string> = {
  pending:"待核对", handled:"已处理", disclosed:"无法核实 · 保留披露", context:"已核背景",
};

export default function ReadingArchiveImpact({draft,revision,delivery=false,open,close}:{
  draft:string; revision:number; delivery?:boolean; open:(item:ArchiveImpactItem)=>void; close?:()=>void;
}) {
  const [view,setView]=useState<Impact>();
  const [error,setError]=useState("");
  const [refresh,setRefresh]=useState(0);
  const [resolved,setResolved]=useState(false);
  const [deliveryOpen,setDeliveryOpen]=useState(false);
  const heading=useRef<HTMLHeadingElement>(null);
  useEffect(()=>{
    if(!delivery)heading.current?.focus();
  },[delivery]);
  useEffect(()=>{
    const controller=new AbortController();
    setView(undefined);setError("");
    async function load(){
      try{
        const response=await fetch("/api/report-reviews/"+draft+"/archive-impact",{signal:controller.signal,cache:"no-store"});
        if(!response.ok)throw new Error(await response.text());
        const data:Impact=await response.json();
        if(!controller.signal.aborted)setView(data);
      }catch(error){if(!controller.signal.aborted)setError(humanError(error));}
    }
    void load();
    return ()=>controller.abort();
  },[draft,revision,refresh]);
  const pending=view?.items.filter(item=>item.state==="pending").length;
  const unclear=view?.items.filter(item=>item.state==="disclosed").length;
  const reviewed=view?.items.filter(item=>item.state==="handled").length;
  const title=delivery?"交付核对 · 本期变化":"本期变化";
  if(deliveryOpen)return <ReadingDeliveryChecks draft={draft} close={()=>{setDeliveryOpen(false);window.requestAnimationFrame(()=>heading.current?.focus());}}/>;
  return <section className="reading-advice-list" aria-label={title}>
    <h4 ref={heading} tabIndex={-1}>{title}{view&&<> · {view.from_month} → {view.to_month}</>}</h4>
    <Space wrap>
      {close&&<Button onClick={close}>返回原文核对</Button>}
      <Button onClick={()=>setDeliveryOpen(true)}>打开正式交付检查</Button>
      <Button onClick={()=>setRefresh(n=>n+1)}>重新读取同一份核对记录</Button>
      <Checkbox checked={resolved} onChange={e=>setResolved(e.target.checked)}>显示已处理</Checkbox>
    </Space>
    <p>两个入口都读取同一草稿的材料、绑定核对和人工决定。待办清零不代表成品已复查；缺少的证据仍要披露。</p>
    {error&&<Alert type="error" showIcon title={error}/>}
    {!error&&!view&&<Spin/>}
    {view&&<>
      <p role="status">{pending} 项待核对 · {unclear} 项需披露 · {reviewed} 项已处理</p>
      {(Object.keys(labels) as Group[]).map(group=>{
        const items=view.items.filter(item=>item.group===group);
        if(!items.length)return null;
        return <section key={group} aria-label={labels[group]}>
          <h5>{labels[group]} · {items.filter(item=>item.state==="pending").length} 项待核对</h5>
          <ul>{items.filter(item=>item.state!=="handled"||resolved).map(item=>
            <li key={item.id}>
              <p><strong>{item.title}</strong> · {states[item.state]}</p>
              <p>{item.detail}</p>
              <Button type="link" onClick={()=>open(item)}>到对应位置核对：{item.title}</Button>
            </li>)}</ul>
        </section>;
      })}
    </>}
  </section>;
}
