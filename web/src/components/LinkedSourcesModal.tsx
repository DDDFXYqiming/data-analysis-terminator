import { useEffect, useState } from "react";
import { Alert, Button, Input, Modal, Space, Tag } from "antd";
import { fetchLinkedSources, auditLinkedFile, saveLinkedDictionary, humanError,
  type LinkedSources, type LinkFileAudit } from "../api";

export function LinkedSourcesModal({profile,onClose,onImported}:{
  profile:string;onClose:()=>void;onImported:()=>void;
}) {
  const [state,setState]=useState<LinkedSources>();
  const [file,setFile]=useState<File>();
  const [keys,setKeys]=useState("");
  const [audit,setAudit]=useState<LinkFileAudit>();
  const [notice,setNotice]=useState("");
  const [error,setError]=useState("");
  const [busy,setBusy]=useState(false);
  useEffect(()=>{
    let live=true;
    fetchLinkedSources(profile).then(s=>{if(live)setState(s)}).catch(e=>{if(live)setError(humanError(e))});
    return ()=>{live=false};
  },[profile]);
  const perform=async (preview:boolean)=>{
    if(!file||!state||busy)return;
    setBusy(true);setError("");setNotice("");
    try {
      if(preview)setAudit(await auditLinkedFile(profile,file,keys));
      else {
        setState(await saveLinkedDictionary(profile,file,state.auxiliary.version));
        setNotice("辅助字典新版本已保存，主记录未改动。");
        onImported();
      }
    } catch(e) {setError(humanError(e));}
    finally {setBusy(false);}
  };
  return <Modal open onCancel={onClose} footer={null} title="数据源与辅助字典" width={620}>
    {error&&<Alert type="error" message={error} showIcon/>}
    {notice&&<Alert type="success" message={notice} showIcon/>}
    {!state&&!error&&<p>读取数据版本…</p>}
    {state&&<>
      {[state.primary,state.auxiliary].map(s=><section key={s.datasetId} aria-label={s.label} style={{marginBlock:14}}>
        <Space><strong>{s.label}</strong><Tag>{s.version? "v"+s.version:"未导入"}</Tag><span>{s.rowCount} 行</span></Space>
        <p className="metric-note">{s.createdAt?new Date(s.createdAt).toLocaleString():"尚无有效批次"}</p>
        <div>{Object.entries(s.fields).map(([name,type])=><Tag key={name}>{name} · {type}</Tag>)}</div>
      </section>)}
      <p>辅助字典只接受 CSV，按原文本保存（含编号前导零）。更新不会改动主表，旧版本继续保留。</p>
      <label>选择待检查或导入的 CSV
        <input type="file" aria-label="待检查或导入的 CSV" accept=".csv,text/csv" disabled={busy} onChange={e=>{
          setFile(e.target.files?.[0]);setAudit(undefined);setNotice("");setError("");
        }}/>
      </label>
      <label style={{display:"block",marginTop:12}}>候选业务键
        <Input aria-label="候选业务键" placeholder="例如 区域,编号；单列或联合键" disabled={busy}
          value={keys} onChange={e=>{setKeys(e.target.value);setAudit(undefined)}} />
      </label>
      <Space style={{marginBlock:12}}>
        <Button onClick={()=>void perform(true)} disabled={!file||!keys.trim()||busy}>检查文件（不导入）</Button>
        <Button type="primary" onClick={()=>void perform(false)} disabled={!file||busy}>
          {state.auxiliary.version?"替换辅助字典":"导入辅助字典"}
        </Button>
      </Space>
      {audit&&<section aria-label="原文件候选键检查">
        <p>{String(audit.summary.status)} · {String(audit.summary.completeRows)} 行完整 · {String(audit.summary.missingRows)} 行缺失 · {String(audit.summary.duplicateGroups)} 个重复组涉及 {String(audit.summary.duplicateRows)} 行</p>
        <p className="metric-note">{audit.note}</p>
        {audit.samples.length>0&&<ul>{audit.samples.map((r,i)=>
          <li key={i}>{String(r.category)}：{String(r.key??"空")} · {String(r.affected)} 行（{String(r.positions)}）</li>)}</ul>}
      </section>}
    </>}
  </Modal>;
}
