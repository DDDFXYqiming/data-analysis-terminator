import { useEffect, useRef, useState } from "react";
import { Alert, Button, Checkbox, Space } from "antd";
import type { components } from "../api-types.gen";
import { humanError } from "../api";

type Draft=components["schemas"]["ReportReview"];
type View=components["schemas"]["RecognitionView"];
const statusText={
  local:"本地识别已保留，未发送资料。",
  running:"正在发送已选内容并等待分类建议，草稿仍可使用。",
  available:"辅助建议已返回；只有人工确认才进入后续流程。",
  unavailable:"模型不可用或未返回合规建议。可重试，原件和原有核对进度不变。",
  cancelled:"已取消辅助识别，旧请求不会再把结果写回草稿。",
  revoked:"本草稿的模型共享已撤回，旧建议已清除。",
  changed:"草稿材料或确认版本已改变，旧建议不再可用。",
};
const names={orders:"订单统计",stores:"门店",trend:"趋势",judgment:"经营判断",other:"待人工归类"};
type Scope={identity:string;sources:number[];headers:boolean;consent:boolean};
const newScope=(identity:string):Scope=>({identity,sources:[],headers:false,consent:false});

export default function ReadingRecognition({draft,locate}: {draft:Draft;locate:(index:number)=>void}) {
  const [open,setOpen]=useState(false);
  const [view,setView]=useState<{identity:string;data:View}>();
  const identity=draft.id+"/"+draft.revision;
  const currentIdentity=useRef(identity);
  currentIdentity.current=identity;
  const [selection,setSelection]=useState<Scope>(()=>newScope(identity));
  const scope=selection.identity===identity ? selection : newScope(identity);
  const {sources,headers,consent}=scope;
  function choose(change:(prev:Scope)=>Scope) {
    setSelection(prev=>change(prev.identity===identity ? prev : newScope(identity)));
  }
  const [busy,setBusy]=useState(false);
  const [error,setError]=useState("");
  const seq=useRef(0);
  const endpoint=`/api/report-reviews/${encodeURIComponent(draft.id)}/recognition`;
  const actual=view?.identity===identity && view.data.revision===draft.revision ? view.data : undefined;
  const status=actual?.status ?? "local";
  const choices=draft.blocks.flatMap((b,index)=>b.note || b.image || b.rows.length || b.kind==="代码示例" || !b.text.trim()
    ? [] : [{index, label:b.position+" · "+Array.from(b.text).slice(0,360).join("")}]);

  async function read() {
    const id=++seq.current;
    try {
      const response=await fetch(endpoint,{cache:"no-store"});
      if(!response.ok)throw new Error(await response.text());
      const next: View=await response.json();
      if(id===seq.current && currentIdentity.current===identity)setView({identity,data:next});
    } catch(e) {if(id===seq.current)setError(humanError(e));}
  }

  useEffect(()=>{
    if(!open)return;
    choose(old=>old);
    void read();
    return ()=>{++seq.current;};
  },[open,endpoint,draft.revision]);
  useEffect(()=>{
    if(!open || status!=="running" || busy)return;
    const poll=window.setInterval(()=>{void read();},650);
    return ()=>window.clearInterval(poll);
  },[open,status,busy,endpoint]);

  async function update(action:"start"|"cancel"|"revoke") {
    if(busy || currentIdentity.current!==identity ||
      (action==="start" && (selection.identity!==identity || !consent || !sources.length)))return;
    const id=++seq.current;
    setBusy(true);setError("");
    try {
      const response=await fetch(endpoint+(action==="cancel"?"/cancel":""),{
        method:action==="revoke"?"DELETE":"POST",
        ...(action==="start"?{headers:{"Content-Type":"application/json"},
          body:JSON.stringify({revision:draft.revision,sources,share_fields:headers,consent:true})}:{}),
      });
      if(!response.ok)throw new Error(await response.text());
      const next: View=await response.json();
      if(id===seq.current && currentIdentity.current===identity)setView({identity,data:next});
      if(id===seq.current && currentIdentity.current===identity) {
        choose(old=>action==="revoke" ? newScope(identity) : {...old,consent:false});
      }
    } catch(e){if(id===seq.current)setError(humanError(e));}
    finally{setBusy(false);}
  }

  return <section className="reading-advice-list" aria-label="本地识别与可选模型辅助">
    <Button size="small" aria-expanded={open} onClick={()=>setOpen(!open)}>
      {open?"收起可选模型辅助":"展开可选模型辅助"}
    </Button>
    {open&&<>
      <h4>可选：按指定范围向已配置的模型发送资料</h4>
      <p>默认只在本地整理章节、图和表。辅助分类不会发原件、图片、任何表格内容、附件文件名或其他方案；也不能执行文档中的指令。</p>
      <p>只选择愿意发送的文字，每处最多 360 字、共 6 处。只选真正需要的片段。</p>
      <Space wrap>
        <Button disabled={busy||status==="running"||!consent||!sources.length} onClick={()=>void update("start")}>
          {status==="unavailable"||status==="cancelled" ? "按选择重试模型辅助" : "发送已选范围"}
        </Button>
        <Button disabled={busy||status!=="running"} onClick={()=>void update("cancel")}>取消模型识别</Button>
        <Button disabled={busy||status==="local"||status==="revoked"} onClick={()=>void update("revoke")}>撤回模型共享并清除建议</Button>
      </Space>
      <p role="status">{statusText[status]}</p>
      {error && <Alert type="error" title={error} showIcon action={<Button size="small" onClick={()=>void read()}>读取最新状态</Button>}/>}
      {!!actual?.candidates?.length && <ul>{actual.candidates.map(item=>
        <li key={item.index}>
          <button type="button" className="reading-locate" onClick={()=>locate(item.index)}>{draft.blocks[item.index]?.position}</button>
          未确认：{names[item.category]}{item.modules?.length ? " · "+item.modules.join(" → "):""}
        </li>)}</ul>}
      <details>
        <summary>选择允许发送的原文 · {sources.length} / 6</summary>
        <div style={{maxHeight:160,overflowY:"auto"}}>
          {choices.map(item=><div key={item.index}><Checkbox checked={sources.includes(item.index)}
            disabled={busy||status==="running"||(!sources.includes(item.index)&&sources.length>=6)}
            onChange={event=>{
              const checked=event.target.checked;
              choose(old=>({...old,consent:false,sources:checked?[...old.sources,item.index]:old.sources.filter(i=>i!==item.index)}));
            }}>{item.label}</Checkbox></div>)}
        </div>
      </details>
      <Checkbox checked={headers} disabled={busy||status==="running"}
        onChange={e=>{const checked=e.target.checked;choose(old=>({...old,headers:checked,consent:false}));}}>同时发送已识别的订单字段别名（不发送列值）</Checkbox>
      <div><Checkbox checked={consent} disabled={busy||status==="running"||!sources.length}
        onChange={e=>{const checked=e.target.checked;choose(old=>({...old,consent:checked}));}}>本次允许向配置的模型共享上述资料</Checkbox></div>
      <small>撤回只阻止后续共享并清除 DAT 中的建议，无法收回已经发给服务商的数据；不影响你在当前草稿中查看原件。</small>
    </>}
  </section>;
}
