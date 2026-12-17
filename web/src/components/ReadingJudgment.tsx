import { useEffect, useState } from "react";
import { Alert, Button, Checkbox, Input, Modal, Space } from "antd";
import type { components } from "../api-types.gen";
import { humanError } from "../api";

type Review = components["schemas"]["AdviceReview"];
type Action = "retain" | "reject" | "adopt" | "revise";
const names={retain:"保留原话",reject:"拒绝建议",adopt:"采纳审阅过的建议",revise:"人工修订"} as const;
const fields={reject:"要拒绝的建议",adopt:"要采纳的建议（手动带入）",revise:"本期修订正文"} as const;

type Suggestion = components["schemas"]["JudgmentSuggestionView"];
const suggestionStatus: Partial<Record<Suggestion["status"],string>> = {
  running:"正在等模型建议 · 可取消或撤回授权", unavailable:"没有可用建议，仍可手动填写",
  cancelled:"已取消本次请求", revoked:"已撤回授权并清除建议", changed:"证据已变化，旧建议不能使用",
};

function ModelSuggestion({url,revision,onUse}:{url:string;revision:number;onUse:(candidate:string,id:string)=>void}) {
  const [view,setView]=useState<Suggestion>();
  const [excerpt,setExcerpt]=useState("");
  const [consent,setConsent]=useState(false);
  const [busy,setBusy]=useState(false);
  const [error,setError]=useState("");
  const [running,setRunning]=useState(false);
  const [submitted,setSubmitted]=useState("");
  const [used,setUsed]=useState("");
  useEffect(()=>{
    const abort=new AbortController();
    let timer:ReturnType<typeof setTimeout>|undefined;
    async function poll() {
      try {
        const response=await fetch(url,{signal:abort.signal});
        if(!response.ok)throw new Error(await response.text());
        const item:Suggestion=await response.json();
        if(abort.signal.aborted)return;
        setView(item);
        if(item.revision===revision&&["running","available"].includes(item.status))timer=setTimeout(()=>void poll(),item.status==="running"?700:2400);
      } catch(error) {if(!abort.signal.aborted)setError(humanError(error));}
    }
    void poll();
    return ()=>{abort.abort();clearTimeout(timer);};
  },[url,revision,running]);
  const current=view?.revision===revision;
  const active=current&&view?.status==="running";
  async function control(action:"start"|"cancel"|"revoke") {
    setBusy(true);setError("");
    try {
      const response=await fetch(action==="cancel"?url+"/cancel":url,
        action==="start"?{method:"POST",headers:{"Content-Type":"application/json"},
          body:JSON.stringify({revision,excerpt:submitted,consent})}
          :{method:action==="revoke"?"DELETE":"POST"});
      if(!response.ok)throw new Error(await response.text());
      const item:Suggestion=await response.json();
      setView(item);setRunning(value=>!value);setConsent(false);
      if(action!=="start"){setSubmitted("");setUsed("");}
    }catch(error){setError(humanError(error));}finally{setBusy(false);}
  }
  async function useCandidate() {
    setBusy(true);setError("");
    try {
      const response=await fetch(url);
      if(!response.ok)throw new Error(await response.text());
      const item:Suggestion=await response.json();
      setView(item);
      if(item.revision===revision&&item.status==="available"&&item.candidate&&item.suggestion_id&&item.suggestion_id===view?.suggestion_id){
        onUse(item.candidate,item.suggestion_id);setUsed(item.suggestion_id);
      }else setError("建议已变化或撤回，未带入正文");
    }catch(error){setError(humanError(error));}finally{setBusy(false);}
  }
  const facts=current?view?.facts:undefined;
  return <section aria-label="可选模型建议">
    <p>默认不调用模型。仅发送下方核对后的去身份摘录和期间汇总，不发送署名、附件或原始表。</p>
    {facts?.current_month ? <>
      <p>将发送：{facts.current_month} 投诉率 {facts.current_rate}%
        {facts.prior_month&&<> · {facts.prior_month} 同口径 {facts.prior_rate}%</>}</p>
      <label>从这一段原话手动摘录（姓名等用 [已隐去] 替换）
        <Input.TextArea aria-label="允许发送的去身份摘录" value={excerpt} maxLength={360} disabled={active||busy}
          onChange={e=>{setExcerpt(e.target.value);setSubmitted("");setConsent(false);}}/>
      </label>
      {!submitted && <Button disabled={active||busy||excerpt.trim().length<4}
        onClick={()=>{setSubmitted(excerpt.trim().replace(/\s+/g," "));setConsent(false);}}>核对将发送的摘录</Button>}
      {submitted && <>
        <p>将发送摘录：{submitted}</p>
        <Checkbox checked={consent} disabled={active||busy} onChange={e=>setConsent(e.target.checked)}>允许仅发送上方摘录和期间汇总</Checkbox>
        <Button disabled={!consent||active||busy} onClick={()=>void control("start")}>生成待人工复核的建议</Button>
      </>}
    </>:<p>需先核对本期试算，且原话来自上期原件，才能生成建议。</p>}
    {current&&view?.status&&suggestionStatus[view.status]&&<p role="status">{suggestionStatus[view.status]}</p>}
    {!current&&view&&<p>请读取最新草稿，未发送任何内容。</p>}
    {active && <Button disabled={busy} onClick={()=>void control("cancel")}>取消模型请求</Button>}
    {current&&view&&["running","available","unavailable","cancelled","changed"].includes(view.status) &&
      <Button disabled={busy} onClick={()=>void control("revoke")}>撤回授权并清除建议</Button>}
    {current&&view?.status==="available"&&view.candidate&& <>
      <Alert type="info" showIcon title="模型建议 · 待人工复核，不是已核实事实" description={view.candidate}/>
      <Button disabled={busy||used===view.suggestion_id} onClick={()=>void useCandidate()}>带入待审正文</Button>
    </>}
    {error&&<Alert type="error" showIcon title={error}/>}
  </section>;
}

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
  const [showModel,setShowModel] = useState(false);
  const [modelCandidate,setModelCandidate] = useState<{text:string;id:string}>();
  const evidence=review.evidence;
  if(!evidence)return null;
  const stored=review.judgments?.[source];
  const ready=evidence.status==="ready";
  const rateConflict=(action==="adopt"||action==="revise") && !!evidence.current_rate &&
    Array.from(candidate.matchAll(/投诉率\s*(?:为|是|：|:)?\s*(\d{1,3}(?:\.\d+)?)\s*[%％]/g))
      .some(match=>Number(match[1])!==Number(evidence.current_rate));

  const suggestionUrl=endpoint.replace(/\/judgment$/, "/suggestion");
  async function save() {
    if(!action || !note.trim() || (action!=="retain"&&!candidate.trim()) || (rateConflict&&!acceptedRate) || conflict || !ready || saving || disabled)return;
    setSaving(true);setError("");
    try {
      if(modelCandidate){
        const current=await fetch(suggestionUrl);
        if(!current.ok)throw new Error(await current.text());
        const item:Suggestion=await current.json();
        if(item.status!=="available"||item.revision!==review.revision||item.suggestion_id!==modelCandidate.id){
          setConflict(true);throw new Error("建议已撤回或证据已变，未保存。可清除候选后手工填写。");
        }
      }
      const response=await fetch(endpoint,{method:"PUT",headers:{"Content-Type":"application/json"},
        body:JSON.stringify({action,note,candidate,acknowledge_rate_conflict:acceptedRate,suggestion_id:modelCandidate?.id ?? "",revision:review.revision})});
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
      {(stored.action==="adopt"||stored.action==="revise") && <p>经人工审阅的正文{stored.ai_assisted?"（AI 辅助拟稿）":""}：{stored.candidate}</p>}
      <p>复核说明：{stored.note}</p>
      {stored.current_rate && <p>作决定时的依据：{stored.month} 投诉率 {stored.current_rate}%
        {stored.prior_rate && <> · 上期同口径 {stored.prior_rate}%</>}</p>}
      {stored.rate_conflict && <Alert showIcon type="warning" title="此表述与试算数字不同，不是已核实统计"/>}
    </>}
    <Space wrap>{(Object.keys(names) as Action[]).map(value=><Button key={value} disabled={!ready||disabled}
      onClick={()=>{setAction(value);setNote(stored?.action===value ? stored.note : "");setCandidate(stored?.action===value ? stored.candidate : "");setAcceptedRate(false);setConflict(false);setError("");setShowModel(false);setModelCandidate(undefined);}}>{names[value]}</Button>)}</Space>
    {action&&<Modal open title={names[action]+" · "+evidence.month} onCancel={()=>{if(!saving)setAction(undefined);}}
      okText="保存本期决定" cancelText="取消" onOk={()=>void save()} confirmLoading={saving}
      okButtonProps={{disabled:disabled||conflict||!ready||!note.trim()||(action!=="retain"&&!candidate.trim())||(rateConflict&&!acceptedRate)}}>
      <p>历史原话（{author}）：{original}</p>
      <Button type="link" onClick={peek}>在原件中核对历史来源</Button>
      {action!=="retain" && <label>{fields[action]}
        <Input.TextArea aria-label={fields[action]} value={candidate}
          onChange={e=>{setCandidate(e.target.value);setAcceptedRate(false);}} maxLength={800}/></label>}
      {action==="adopt" && <>
        <p>可粘贴已读建议，或单独授权生成。只有明确保存才写入本期。</p>
        {!showModel?
          <Button onClick={()=>setShowModel(true)}>准备模型建议</Button>:
          <ModelSuggestion key={String(review.revision)+suggestionUrl} url={suggestionUrl} revision={review.revision}
            onUse={(text,id)=>{setCandidate(text);setModelCandidate({text,id});setAcceptedRate(false);}}/>}
        {modelCandidate&&<Button onClick={()=>{if(candidate===modelCandidate.text)setCandidate("");
          setModelCandidate(undefined);setConflict(false);setError("");}}>清除带入的模型候选</Button>}
      </>}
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
