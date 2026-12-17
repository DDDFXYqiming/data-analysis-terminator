import { useState } from "react";
import { Alert, Button, Checkbox, Input, Modal, Space } from "antd";
import type { components } from "../api-types.gen";
import { humanError } from "../api";

type Review = components["schemas"]["AdviceReview"];
type Action = "retain" | "reject" | "adopt" | "revise";
const names={retain:"保留原话",reject:"拒绝建议",adopt:"采纳审阅过的建议",revise:"人工修订"} as const;
const fields={reject:"要拒绝的建议",adopt:"要采纳的建议（手动带入）",revise:"本期修订正文"} as const;

export default function ReadingJudgment({endpoint, review, source, original, author, refresh, reload, peek, disabled}: {
  endpoint:string; review:Review; source:number; original:string; author:string; refresh:(r:Review)=>void; reload:()=>Promise<boolean>; peek:()=>void; disabled:boolean;
}) {
  const [action,setAction] = useState<Action>();
  const [note,setNote] = useState("");
  const [candidate,setCandidate] = useState("");
  const [acceptedRate,setAcceptedRate] = useState(false);
  const [conflict,setConflict] = useState(false);
  const [saving,setSaving] = useState(false);
  const [error,setError] = useState("");
  const evidence=review.evidence;
  if(!evidence)return null;
  const stored=review.judgments?.[source];
  const ready=evidence.status==="ready";
  const rateConflict=(action==="adopt"||action==="revise") && !!evidence.current_rate &&
    Array.from(candidate.matchAll(/投诉率\s*(?:为|是|：|:)?\s*(\d{1,3}(?:\.\d+)?)\s*[%％]/g))
      .some(match=>Number(match[1])!==Number(evidence.current_rate));

  async function save() {
    if(!action || !note.trim() || (action!=="retain"&&!candidate.trim()) || (rateConflict&&!acceptedRate) || conflict || !ready || saving || disabled)return;
    setSaving(true);setError("");
    try {
      const response=await fetch(endpoint,{method:"PUT",headers:{"Content-Type":"application/json"},
        body:JSON.stringify({action,note,candidate,acknowledge_rate_conflict:acceptedRate,revision:review.revision})});
      if(response.status===409)setConflict(true);
      if(!response.ok)throw new Error(await response.text());
      refresh(await response.json());
      setAction(undefined);setNote("");setCandidate("");setAcceptedRate(false);setConflict(false);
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
    {stored && <>
      {(stored.action==="adopt"||stored.action==="revise") && <p>经人工审阅的正文：{stored.candidate}</p>}
      <p>复核说明：{stored.note}</p>
      {stored.current_rate && <p>作决定时的依据：{stored.month} 投诉率 {stored.current_rate}%
        {stored.prior_rate && <> · 上期同口径 {stored.prior_rate}%</>}</p>}
      {stored.rate_conflict && <Alert showIcon type="warning" title="此表述与试算数字不同，不是已核实统计"/>}
    </>}
    <Space wrap>{(Object.keys(names) as Action[]).map(value=><Button key={value} disabled={!ready||disabled}
      onClick={()=>{setAction(value);setNote(stored?.action===value ? stored.note : "");setCandidate(stored?.action===value ? stored.candidate : "");setAcceptedRate(false);setConflict(false);setError("");}}>{names[value]}</Button>)}</Space>
    {action&&<Modal open title={names[action]+" · "+evidence.month} onCancel={()=>{if(!saving)setAction(undefined);}}
      okText="保存本期决定" cancelText="取消" onOk={()=>void save()} confirmLoading={saving}
      okButtonProps={{disabled:disabled||conflict||!ready||!note.trim()||(action!=="retain"&&!candidate.trim())||(rateConflict&&!acceptedRate)}}>
      <p>历史原话（{author}）：{original}</p>
      <Button type="link" onClick={peek}>在原件中核对历史来源</Button>
      {action!=="retain" && <label>{fields[action]}
        <Input.TextArea aria-label={fields[action]} value={candidate}
          onChange={e=>{setCandidate(e.target.value);setAcceptedRate(false);}} maxLength={800}/></label>}
      {action==="adopt" && <p>可粘贴已读建议；系统不会在这里生成或验证建议来源。只有明确保存才写入本期。</p>}
      {rateConflict && <Alert type="warning" showIcon title={`文字中的投诉率与本期试算 ${evidence.current_rate}% 不同`}
        description={<Checkbox checked={acceptedRate} onChange={e=>setAcceptedRate(e.target.checked)}>
          已核对，保留人工表述且标为非已核实数值
        </Checkbox>}/>}
      <label>本期复核说明<Input.TextArea aria-label="本期复核说明" value={note} onChange={e=>setNote(e.target.value)} maxLength={800}/></label>
      <p>保存只修改本期草稿。之后交接时可单独选择把审阅结果纳入成品，不覆盖原件，也不成为通用规则。</p>
      {conflict && <Button onClick={async()=>{if(await reload()){setAcceptedRate(false);setConflict(false);setError("");}}}>读取最新版本并保留输入</Button>}
      {error&&<Alert type="error" showIcon title={error}/>}
    </Modal>}
  </section>;
}
