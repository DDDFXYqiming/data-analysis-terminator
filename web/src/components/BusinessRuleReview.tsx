import SubtableRuleEditor from "./SubtableRuleEditor";
import TerminologyRuleEditor from "./TerminologyRuleEditor";
import BusinessRuleHistory from "./BusinessRuleHistory";
import SharedThresholdReview from "./SharedThresholdReview";
import { useEffect, useRef, useState } from "react";
import { Alert, Button, Input, InputNumber, Modal, Radio, Select, Space, Table } from "antd";
import { confirmRule, previewRule, scopes, statusOf, targetsFor, type RuleMutation, type RulePreview, type RulePurpose, type ChatRuleSuggestion, type RuleScope, type Ranking } from "../businessRules";

const number=(value:number)=>value.toLocaleString("en-US");
const nameOf=(error:unknown)=>error instanceof Error?error.message:"业务规则暂时不可用";

export default function BusinessRuleReview({profile,close,changed,initial}:{profile:string;close:()=>void;changed:()=>void;initial?:Extract<ChatRuleSuggestion,{kind:"ranking"}>}){
  const [available,setAvailable]=useState<Awaited<ReturnType<typeof targetsFor>>>();
  const [metric,setMetric]=useState("");
  const [purpose,setPurpose]=useState<RulePurpose|"terminology"|"sample">("ranking");
  const [ordersAbove,setOrdersAbove]=useState(2000);
  const [scope,setScope]=useState<RuleScope>(initial?.scope??"profile");
  const [threshold,setThreshold]=useState<number>(initial?.threshold??30);
  const [targets,setTargets]=useState<string[]>([]);
  const [status,setStatus]=useState<Awaited<ReturnType<typeof statusOf>>>();
  const [preview,setPreview]=useState<RulePreview>();
  const [reason,setReason]=useState("");
  const [decisionReason,setDecisionReason]=useState("");
  const [initialSource,setInitialSource]=useState(initial?.source);
  const [busy,setBusy]=useState(false);
  const [receipt,setReceipt]=useState("");
  const [tick,reload]=useState(0);
  const request=useRef<AbortController | undefined>(undefined);
  const active=available?.targets.find(row=>row.contract.metric===metric);
  useEffect(()=>{
    const controller=new AbortController();
    void targetsFor(profile,controller.signal).then(value=>{
      if(controller.signal.aborted)return;
      setAvailable(value);setMetric(value.targets[0]?.contract.metric??"");
    }).catch(e=>{if(!controller.signal.aborted)setReason(nameOf(e));});
    return ()=>{controller.abort();request.current?.abort();};
  },[profile]);
  useEffect(()=>{
    setStatus(undefined);
    if(!active||(purpose==="terminology"||purpose==="sample"))return;
    const controller=new AbortController();
    void statusOf(profile,active.contract,{},controller.signal,purpose).then(value=>{
      if(!controller.signal.aborted)setStatus(value);
    }).catch(e=>{if(!controller.signal.aborted)setReason(nameOf(e));});
    return ()=>controller.abort();
  },[active,profile,purpose,tick]);

  const begin=()=>{
    request.current?.abort();
    setReason("");setReceipt("");setBusy(true);
    const controller=new AbortController();
    request.current=controller;
    return controller;
  };
  const dryRun=(mutation:RuleMutation)=>{
    if(!active||busy||(purpose==="terminology"||purpose==="sample"))return;
    const ctl=begin();
    setPreview(undefined);
    void previewRule(profile,active.contract,{},{...mutation,reason:decisionReason.trim()},ctl.signal,purpose,
      mutation.action==="apply"&&purpose==="ranking" ? initialSource : undefined).then(value=>{
      if(!ctl.signal.aborted)setPreview(value);
    }).catch(e=>{if(!ctl.signal.aborted)setReason(nameOf(e));})
      .finally(()=>{if(!ctl.signal.aborted)setBusy(false);});
  };
  const commit=()=>{
    if(!active||!preview||busy||(purpose==="terminology"||purpose==="sample"))return;
    const ctl=begin();
    void confirmRule(profile,active.contract,{},preview.token,ctl.signal,purpose).then(value=>{
      if(ctl.signal.aborted)return;
      setPreview(undefined);setInitialSource(undefined);setDecisionReason("");setReceipt("已确认规则 v"+value.version);reload(t=>t+1);changed();
    }).catch(e=>{
      if(!ctl.signal.aborted){setReason(nameOf(e));setPreview(undefined);reload(t=>t+1);}
    }).finally(()=>{if(!ctl.signal.aborted)setBusy(false);});
  };

  const setAndClear=()=>{setPreview(undefined);setReceipt("");setReason("");};
  const rendering=(title:string,v:Ranking)=>active&&<section aria-label={title}>
    <p>{title} · 有效订单 {number(v.total_orders)} · 正式 {v.ranked} 家 · 新店单列 {v.new} 家 · 缺依据 {v.missing} 家</p>
    <Table size="small" pagination={v.rows.length>10?{pageSize:10}:false}
      rowKey={r=>String(r.row[active.contract.shop])} dataSource={v.rows}
      columns={[
        {title:"门店",key:"shop",render:(_,r)=>String(r.row[active.contract.shop])},
        {title:"有效订单",key:"orders",render:(_,r)=>number(Number(r.row[active.contract.orders]))},
        {title:"营业天数",key:"days",render:(_,r)=>r.row[active.contract.min_days]==null
          ? "缺依据" : r.row[active.contract.min_days]===r.row[active.contract.max_days]
            ? String(r.row[active.contract.min_days])
            : String(r.row[active.contract.min_days])+"–"+String(r.row[active.contract.max_days])},
        {title:"名次",key:"rank",render:(_,r)=>r.rank??(r.status==="new"?"新店单列":"缺依据，待人工核对")},
      ]}/>
  </section>;

  return <Modal open title="业务规则" width={920} destroyOnHidden onCancel={busy?undefined:close}
    closable={!busy} maskClosable={!busy}
    footer={preview?[
      <Button key="ignore" disabled={busy} onClick={()=>{setPreview(undefined);setReceipt("未采用，原榜单和规则不变");}}>放弃，不采用</Button>,
      <Button key="apply" type="primary" loading={busy} onClick={commit}>确认应用预览中的规则</Button>,
    ]:[<Button key="close" disabled={busy} onClick={close}>关闭</Button>]}>
    {reason&&<Alert showIcon type="warning" message={reason}/>}
    {receipt&&<Alert showIcon type="success" message={receipt}/>}
    <p><Radio.Group aria-label="规则用途" value={purpose} disabled={busy} onChange={e=>{
      setPurpose(e.target.value as RulePurpose|"terminology"|"sample");setAndClear();
    }} options={[{value:"ranking",label:"榜单门槛"},{value:"exception",label:"异常人工复核"},{value:"terminology",label:"摘要术语"},{value:"sample",label:"子表样本"}]}/></p>
    {purpose==="sample"&&<SubtableRuleEditor profile={profile} changed={()=>{reload(x=>x+1);changed();}}/>}
    {purpose==="terminology"&&<TerminologyRuleEditor profile={profile} changed={()=>{reload(x=>x+1);changed();}}/>}
    {purpose!=="terminology"&&purpose!=="sample"&&available&&!active&&<Alert type="info" showIcon message={available.reason??"无可核验榜单"}/>}
    {purpose!=="terminology"&&purpose!=="sample"&&active&&<>
      <Space wrap>
        <Select aria-label="选择榜单" value={metric} options={available?.targets.map(t=>({value:t.contract.metric,label:t.label}))}
          onChange={v=>{setMetric(v);setTargets([]);setAndClear();}} disabled={busy}/>
        <InputNumber aria-label="新店营业天数门槛" min={1} max={3650} precision={0} value={threshold}
          onChange={v=>{setThreshold(v??30);setAndClear();}} disabled={busy}/>
        {purpose==="ranking"?<span>天以下门店单列，订单仍计入全区</span>:<>
          <span>天以下，同时有效订单超过</span>
          <InputNumber aria-label="异常订单数下界" min={0} max={100000000} precision={0} value={ordersAbove}
            onChange={v=>{setOrdersAbove(v??2000);setAndClear();}} disabled={busy}/>
          <span>单，提醒人工复核；不改变排名或订单</span>
        </>}
      </Space>
      <p>请选择规则何时生效{status?.period?" · 当前期次 "+status.period:""}</p>
      <Radio.Group aria-label="生效范围" value={scope} disabled={busy} onChange={e=>{setScope(e.target.value as RuleScope);setAndClear();}}
        options={Object.entries(scopes).map(([value,label])=>({value,label,disabled:value==="once"&&!status?.period
          ||value==="general"&&!active.compatible_profiles.length}))}/>
      {scope==="general"&&<Select mode="multiple" aria-label="通用规则的已获准方案" style={{minWidth:200}}
        value={targets} options={active.compatible_profiles.map(x=>({value:x,label:x}))} disabled={busy}
        onChange={x=>{setTargets(x);setAndClear();}}/>}
      <p><label>采用理由（本方案可读，不随规则共享）<Input aria-label="规则采用理由" placeholder="可选，不粘贴原话或私密信息"
        value={decisionReason} maxLength={300} disabled={busy} onChange={event=>{setDecisionReason(event.target.value);setAndClear();}}/></label></p>
      <p><Button loading={busy} disabled={!status||scope==="general"&&!targets.length||scope==="once"&&!status.period}
        onClick={()=>dryRun({action:"apply",decision:{scope,threshold,targets:[profile,...(scope==="general"?targets:[])],...(purpose==="exception"?{orders_above:ordersAbove}:{})}})}>
        预览实际影响
      </Button></p>
      {!preview&&status&&<section aria-label="规则版本">
        <h3>已确认规则版本</h3>
        {status.active&&<p>当前 v{status.active.version}：{status.active.threshold} 天
          {status.active.orders_above!=null&&"且超过 "+number(status.active.orders_above)+" 单"} · {scopes[status.active.scope]}</p>}
        {status.history.map(r=><p key={r.version}><Space wrap>
          <span>v{r.version} · {r.threshold} 天 · {scopes[r.scope]} {r.period} · {r.enabled?"启用":"停用"} · {new Date(r.created*1000).toLocaleString()}</span>
          <Button size="small" disabled={busy||!!r.period&&r.period!==status.period} onClick={()=>dryRun({action:"restore",previous:r.version})}>预览恢复</Button>
          {r.version===status.active?.version&&<Button size="small" disabled={busy} onClick={()=>dryRun({action:"disable",previous:r.version})}>预览停用</Button>}
        </Space></p>)}
      </section>}
      {preview&&<section aria-label="规则预览">
        <Alert type="info" showIcon message="预览未发布。原始有效订单和旧成品不变，确认后才应用。"/>
        {preview.sourceLinked===false&&<p role="status">未能核验对话来源，本次可人工审阅，但不关联原话。</p>}
        {Object.entries(preview.impact).map(([name,entry])=><div key={name}>
          <h3>{name===profile?"当前方案":name} · 数据 v{entry.dataset_version}</h3>
          {entry.overridden&&<p>已有更具体的规则，本期此范围的名次不变</p>}
          {rendering("应用前",entry.before)}
          {rendering("应用后",entry.after)}
          {entry.alerts&&<section aria-label="本期需人工复核">
            <h4>本期需人工复核</h4>
            {entry.alerts.length?entry.alerts.map(item=><p key={item.id}>{item.title}：{item.reference}</p>):<p>已核实范围未命中此条件</p>}
          </section>}
        </div>)}
      </section>}
    </>}
    <SharedThresholdReview key={profile} profile={profile} onChanged={()=>{reload(n=>n+1);changed();}}/>
    <BusinessRuleHistory profile={profile} revision={tick}/>
  </Modal>;
}
