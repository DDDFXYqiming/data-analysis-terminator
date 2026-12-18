import { Alert, Button, Input, InputNumber, Radio, Select, Space, Table } from "antd";
import { useEffect, useRef, useState } from "react";
import { sampleConfirm, samplePreview, sampleStatus, sampleTargets, type RuleMutation } from "../businessRules";

type TargetSet=Awaited<ReturnType<typeof sampleTargets>>;
type Preview=Awaited<ReturnType<typeof samplePreview>>;
type Status=Awaited<ReturnType<typeof sampleStatus>>;
const number=(n:number)=>n.toLocaleString("en-US");

export default function SubtableRuleEditor({profile,changed}:{profile:string;changed:()=>void}){
  const [choices,choose]=useState<TargetSet>();
  const [id,select]=useState("");
  const [scope,setScope]=useState<"once"|"profile">("profile");
  const [days,setDays]=useState(30);
  const [reason,setReason]=useState("");
  const [view,setView]=useState<Status>();
  const [proposal,propose]=useState<Preview>();
  const [error,fail]=useState("");
  const [receipt,ack]=useState("");
  const [busy,setBusy]=useState(false);
  const [revision,refresh]=useState(0);
  const request=useRef<AbortController|undefined>(undefined);
  const option=choices?.targets.find(x=>x.target.block.block_id===id);
  const message=(e:unknown)=>e instanceof Error?e.message:"未能核验当前子表";
  useEffect(()=>{
    const ctl=new AbortController();
    choose(undefined);select("");propose(undefined);fail("");ack("");setBusy(false);
    void sampleTargets(profile,ctl.signal).then(data=>{
      if(!ctl.signal.aborted){choose(data);select(data.targets[0]?.target.block.block_id??"");}
    }).catch(e=>{if(!ctl.signal.aborted)fail(message(e));});
    return ()=>{ctl.abort();request.current?.abort();};
  },[profile]);
  useEffect(()=>{
    setView(undefined);
    if(!option)return;
    const ctl=new AbortController();
    void sampleStatus(profile,option.target,ctl.signal).then(next=>{
      if(!ctl.signal.aborted){setView(next);if(!next.period)setScope("profile");}
    }).catch(e=>{if(!ctl.signal.aborted)fail(message(e));});
    return ()=>ctl.abort();
  },[profile,option,revision]);
  const begin=()=>{
    request.current?.abort();
    const ctl=new AbortController();request.current=ctl;
    fail("");ack("");setBusy(true);
    return ctl;
  };
  const check=async(mutation:RuleMutation)=>{
    if(!option)return;
    const ctl=begin();propose(undefined);
    try {
      const proposal=await samplePreview(profile,option.target,{...mutation,reason:reason.trim()},ctl.signal);
      if(!ctl.signal.aborted)propose(proposal);
    } catch(e){if(!ctl.signal.aborted)fail(message(e));}
    finally{if(!ctl.signal.aborted)setBusy(false);}
  };
  const apply=async()=>{
    if(!option||!proposal)return;
    const ctl=begin();
    try {
      const recorded=await sampleConfirm(profile,option.target,proposal.token,ctl.signal);
      if(!ctl.signal.aborted){
        ack("已确认子表规则 v"+recorded.version);propose(undefined);refresh(x=>x+1);changed();
      }
    } catch(e){if(!ctl.signal.aborted){fail(message(e));propose(undefined);}}
    finally{if(!ctl.signal.aborted)setBusy(false);}
  };
  return <section aria-label="子表样本规则">
    <p>只改指定子表的订单范围。全区、其他表及历史报告都不变。</p>
    {error&&<Alert type="warning" showIcon message={error}/>}
    {receipt&&<Alert type="success" showIcon message={receipt}/>}
    {choices?.reason&&<Alert type="info" showIcon message={choices.reason}/>}
    {option&&<>
      <Space wrap>
        <Select aria-label="指定子表" value={id} style={{minWidth:280}} disabled={busy}
          options={choices?.targets.map(x=>({label:x.label,value:x.target.block.block_id}))}
          onChange={v=>{select(v);propose(undefined);ack("");fail("");}}/>
        <InputNumber aria-label="子表营业天数门槛" value={days} min={1} max={3650} precision={0} disabled={busy}
          onChange={n=>{setDays(n??30);propose(undefined);}}/>
        <span>天以下已核实的新店排除；缺营业天数仍保留</span>
      </Space>
      <p><Radio.Group aria-label="子表规则范围" value={scope} disabled={busy}
        options={[{value:"profile",label:"当前方案"},{value:"once",label:"仅本期",disabled:!view?.period}]}
        onChange={e=>{setScope(e.target.value);propose(undefined);}}/></p>
      <p><label>采用理由（本方案可读）<Input aria-label="子表规则采用理由" value={reason} placeholder="可选，不粘贴原话或私密信息"
        maxLength={300} disabled={busy} onChange={e=>{setReason(e.target.value);propose(undefined);}}/></label></p>
      <Space wrap>
        <Button loading={busy} disabled={!view} onClick={()=>void check({action:"apply",decision:{scope,threshold:days,targets:[profile]}})}>预览子表范围变化</Button>
        {view?.active&&<Button disabled={busy} onClick={()=>void check({action:"disable",previous:view.active!.version})}>预览停用当前规则</Button>}
      </Space>
      {view?.active&&<p>当前有效规则 v{view.active.version} · {view.active.threshold} 天</p>}
      {view?.history?.some(row=>!row.enabled)&&<details><summary>历史子表规则</summary>
        {view.history.filter(row=>row.enabled).map(row=><p key={row.version}>v{row.version} · {row.threshold} 天{" "}
          <Button size="small" disabled={busy} onClick={()=>void check({action:"restore",previous:row.version})}>预览恢复</Button></p>)}
      </details>}
    </>}
    {proposal&&<>
      <Table aria-label="子表规则影响" size="small" pagination={false}
        dataSource={[{stage:"采用前",...proposal.before},{stage:"采用后",...proposal.after}]}
        rowKey="stage"
        columns={[
          {title:"",dataIndex:"stage"},
          {title:"指定子表有效订单",dataIndex:"subtable_orders",render:number},
          {title:"全区有效订单",dataIndex:"total_orders",render:number},
          {title:"排除门店",dataIndex:"excluded_shops",render:number},
          {title:"缺依据仍保留",dataIndex:"unverified",render:number},
        ]}/>
      <Space><Button disabled={busy} onClick={()=>{propose(undefined);ack("未采用，原数据和规则不变");}}>放弃子表预览</Button>
        <Button type="primary" loading={busy} onClick={()=>void apply()}>确认只改变指定子表</Button></Space>
    </>}
  </section>;
}
