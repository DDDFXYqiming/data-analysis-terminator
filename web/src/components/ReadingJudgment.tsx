import { useState } from "react";
import { Alert, Button, Input, Modal, Space } from "antd";
import type { components } from "../api-types.gen";
import { humanError } from "../api";

type Review = components["schemas"]["AdviceReview"];
type Action = "retain" | "reject";
const names={retain:"保留原话",reject:"拒绝建议"} as const;

export default function ReadingJudgment({endpoint, review, source, original, author, refresh, disabled}: {
  endpoint:string; review:Review; source:number; original:string; author:string; refresh:(r:Review)=>void; disabled:boolean;
}) {
  const [action,setAction] = useState<Action>();
  const [note,setNote] = useState("");
  const [candidate,setCandidate] = useState("");
  const [saving,setSaving] = useState(false);
  const [error,setError] = useState("");
  const evidence=review.evidence;
  if(!evidence)return null;
  const stored=review.judgments?.[source];
  const ready=evidence.status==="ready";

  async function save() {
    if(!action || !note.trim() || (action==="reject"&&!candidate.trim()) || !ready || saving || disabled)return;
    setSaving(true);setError("");
    try {
      const response=await fetch(endpoint,{method:"PUT",headers:{"Content-Type":"application/json"},
        body:JSON.stringify({action,note,candidate,revision:review.revision})});
      if(!response.ok)throw new Error(await response.text());
      refresh(await response.json());
      setAction(undefined);setNote("");setCandidate("");
    }catch(error){setError(humanError(error));}finally{setSaving(false);}
  }

  return <section className="reading-advice-list" aria-label="本期经营判断">
    <h4>{evidence.month} · 本期经营判断</h4>
    <p>{author}：{original}</p>
    {evidence.status==="changed" ? <p>数据或期间已变化，需重新试算并核对。</p>
      : evidence.current_rate ? <p>本期订单投诉率 {evidence.current_rate}%
        {evidence.comparable && <> · 上期同口径 {evidence.prior_rate}%</>}</p>
      : <p>本期缺少可核实的订单投诉率。</p>}
    <p>投诉率变化不是经营做法产生效果的因果证据。对照、现场观察等依据需另行核实。</p>
    <p>{stored ? (stored.stale ? "证据待复核 · 原决定：" : "本期人工决定：")+names[stored.action] : "待人工判断"}</p>
    {stored && <p>复核说明：{stored.note}</p>}
    <Space wrap>{(Object.keys(names) as Action[]).map(value=><Button key={value} disabled={!ready||disabled}
      onClick={()=>{setAction(value);setError("");}}>{names[value]}</Button>)}</Space>
    {action&&<Modal open title={names[action]+" · "+evidence.month} onCancel={()=>{if(!saving)setAction(undefined);}}
      okText="保存本期决定" cancelText="取消" onOk={()=>void save()} confirmLoading={saving}
      okButtonProps={{disabled:disabled||!ready||!note.trim()||(action==="reject"&&!candidate.trim())}}>
      <p>历史原话（{author}）：{original}</p>
      {action==="reject" && <label>要拒绝的建议（人工录入）
        <Input.TextArea aria-label="要拒绝的建议" value={candidate} onChange={e=>setCandidate(e.target.value)} maxLength={800}/></label>}
      <label>本期复核说明<Input.TextArea aria-label="本期复核说明" value={note} onChange={e=>setNote(e.target.value)} maxLength={800}/></label>
      <p>仅记入这份历史草稿，不修改原话、正式报告或业务规则。</p>
      {error&&<Alert type="error" showIcon title={error}/>}
    </Modal>}
  </section>;
}
