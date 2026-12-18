import { useEffect, useRef, useState } from "react";
import { Alert, Button, Input, Radio, Select, Space } from "antd";
import { scopes,termConfirm,termPreview,termStatus,termTargets,type TermChoice,type TermPreview } from "../businessRules";

export default function TerminologyRuleEditor({profile,changed}:{profile:string;changed:()=>void}){
  const [sections,setSections]=useState<TermChoice[]>();
  const [section,setSection]=useState("");
  const [scope,setScope]=useState<"once"|"profile">("profile");
  const [previous,setPrevious]=useState("");
  const [preferred,setPreferred]=useState("");
  const [sample,setSample]=useState("");
  const [reason,setReason]=useState("");
  const [view,setView]=useState<Awaited<ReturnType<typeof termStatus>>>();
  const [preview,setPreview]=useState<TermPreview>();
  const [status,setStatus]=useState("");
  const [error,setError]=useState("");
  const [busy,setBusy]=useState(false);
  const [update,reload]=useState(0);
  const current=useRef<AbortController|undefined>(undefined);
  const clear=()=>{setPreview(undefined);setStatus("");setError("");};
  useEffect(()=>{
    const ctl=new AbortController();
    void termTargets(profile,ctl.signal).then(data=>{
      if(!ctl.signal.aborted){setSections(data.sections);setSection(data.sections[0]?.id??"");}
    }).catch(e=>{if(!ctl.signal.aborted)setError(e.message);});
    return()=>{ctl.abort();current.current?.abort();};
  },[profile]);
  useEffect(()=>{
    setView(undefined);
    if(!section)return;
    const ctl=new AbortController();
    void termStatus(profile,section,ctl.signal).then(data=>{
      if(!ctl.signal.aborted)setView(data);
    }).catch(e=>{if(!ctl.signal.aborted)setError(e.message);});
    return()=>ctl.abort();
  },[profile,section,update]);
  const action=<T,>(run:(signal:AbortSignal)=>Promise<T>,done:(v:T)=>void)=>{
    if(busy)return;
    current.current?.abort();
    const ctl=new AbortController();current.current=ctl;setBusy(true);setError("");setStatus("");
    void run(ctl.signal).then(x=>{if(!ctl.signal.aborted)done(x);})
      .catch(e=>{if(!ctl.signal.aborted)setError(e.message);})
      .finally(()=>{if(!ctl.signal.aborted)setBusy(false);});
  };
  return <section aria-label="摘要术语">
    <Alert showIcon type="info" message="只用于选中的新生成摘要，不改人工原话、归档或证据；模型未生成时留给人工核对。"/>
    {error&&<Alert showIcon type="warning" message={error}/>}
    {status&&<Alert showIcon type="success" message={status}/>}
    {sections&&!sections.length&&<p>此方案未配置可确认来源的新摘要。</p>}
    {!!sections?.length&&<>
      <p><Space wrap>
        <Select aria-label="术语适用的新摘要" value={section} options={sections.map(x=>({value:x.id,label:x.label}))}
          onChange={v=>{setSection(v);clear();}} disabled={busy}/>
        <Radio.Group aria-label="术语生效范围" value={scope} disabled={busy}
          options={[{label:"当前方案",value:"profile"},{label:"仅本期",value:"once",disabled:!view?.period}]}
          onChange={e=>{setScope(e.target.value);clear();}}/>
      </Space></p>
      <Space wrap>
        <Input aria-label="原用词" placeholder="原用词" value={previous} disabled={busy} onChange={e=>{setPrevious(e.target.value);clear();}}/>
        <Input aria-label="推荐用词" placeholder="推荐用词" value={preferred} disabled={busy} onChange={e=>{setPreferred(e.target.value);clear();}}/>
      </Space>
      <p><Input.TextArea aria-label="要审阅的示例摘要" placeholder="可选：输入示例句对照，不会改已经保存的文字"
        value={sample} maxLength={700} disabled={busy} onChange={e=>{setSample(e.target.value);clear();}}/></p>
      <p><label>采用理由（本方案可读）<Input aria-label="术语规则采用理由" value={reason} placeholder="可选，不粘贴原话或私密信息"
        maxLength={300} disabled={busy} onChange={e=>{setReason(e.target.value);clear();}}/></label></p>
      <Button loading={busy} disabled={!view||!previous.trim()||!preferred.trim()||previous===preferred||scope==="once"&&!view.period}
        onClick={()=>action(sig=>termPreview(profile,section,{action:"apply",reason:reason.trim(),decision:{scope,targets:[profile],
          terminology:{section,source:previous,preferred,avoid_unsupported_causality:true}}},sample,sig),setPreview)}>预览术语草案</Button>
      {preview&&<section aria-label="术语预览">
        <p>原句：{preview.before||"未填示例"}</p><p>拟呈现：{preview.after||"无替换示例"}</p>
        {preview.overridden&&<p>已有更具体的本期设置，本期保持原规则</p>}
        {preview.warnings.map(note=><p role="status" key={note}>{note}</p>)}
        <Space>
          <Button disabled={busy} onClick={()=>{setPreview(undefined);setStatus("未采用，原规则和文字不变");}}>放弃术语草案</Button>
          <Button type="primary" loading={busy} onClick={()=>action(sig=>termConfirm(profile,section,preview.token,sig),rec=>{
            setPreview(undefined);setStatus("已确认术语规则 v"+rec.version);reload(x=>x+1);changed();
          })}>确认术语规则</Button>
        </Space>
      </section>}
      <section aria-label="术语版本">
        {view?.active?.terminology&&<p>当前 v{view.active.version} · {view.active.terminology.preferred}</p>}
        {view?.history.map(r=><p key={r.version}><Space wrap>
          <span>v{r.version} · {r.terminology?.preferred} · {scopes[r.scope]} · {r.enabled?"启用":"停用"}</span>
          <Button disabled={busy||!!r.period&&r.period!==view.period} size="small"
            onClick={()=>action(sig=>termPreview(profile,section,{action:"restore",previous:r.version,reason:reason.trim()},sample,sig),setPreview)}>预览恢复术语</Button>
          {r.version===view.active?.version&&<Button disabled={busy} size="small"
            onClick={()=>action(sig=>termPreview(profile,section,{action:"disable",previous:r.version,reason:reason.trim()},sample,sig),setPreview)}>预览停用术语</Button>}
        </Space></p>)}
      </section>
    </>}
  </section>;
}
