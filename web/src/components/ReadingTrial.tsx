import { useEffect, useState } from "react";
import { Alert, Button, Input, Select, Space, Spin } from "antd";
import type { components } from "../api-types.gen";
import { humanError } from "../api";
type Review=components["schemas"]["TrialReview"];
type Draft=components["schemas"]["ReportReview"];
type Fields=components["schemas"]["TrialFields"];
type Period=components["schemas"]["TrialPeriod"];
type Choice=components["schemas"]["TrialDecision"]["model"];
const names={orders:"按订单号去重",rows:"按有效明细行",skip:"暂时跳过",pending:"待人工确认"} as const;
const labels={order:"订单号列",status:"取消状态列",complaint:"投诉标记列"} as const;
const cols=Object.keys(labels) as Array<keyof typeof labels>;

function Result({period:p,k,showDelta=true}:{period:Period;k:"orders"|"rows";showDelta?:boolean}) {
  const result=p[k];
  if(!result)return null;
  return <div className="trial-result">
    <strong>{names[k]}</strong>
    <p>{result.numerator.toLocaleString("zh-CN")} / {result.denominator.toLocaleString("zh-CN")}
      {" · "}{result.rate ? result.rate+"%" : "分母为零，无法核对"}</p>
    {result.matches_source!=null && <p>{result.matches_source ? "报表数字吻合，仅为候选" : "与历史成稿不符"}</p>}
    {showDelta&&<p>环比 {result.mom ? result.mom+" 个百分点" : "基期待核对"} · 同比 {result.yoy ? result.yoy+" 个百分点" : "去年同期缺失或待核对"}</p>}
  </div>;
}

function ArchiveImpact({draft,review,dirty}:{draft:Draft;review:Review;dirty:boolean}) {
  const archive=draft.archive;
  if(!archive)return null;
  const prior=review.periods.find(p=>p.month===archive.month)?.orders;
  const current=review.periods.find(p=>p.month===archive.next_month)?.orders;
  const sameScope=(draft.scopes[archive.month]||"").trim()===(draft.scopes[archive.next_month]||"").trim();
  const fresh=!review.stale&&!dirty;
  const comparable=Boolean(fresh && sameScope && prior?.denominator && current?.denominator);
  const rows=[
    {label:"有效订单",key:"denominator"}, {label:"投诉订单",key:"numerator"}, {label:"投诉率",key:"rate"},
  ] as const;
  const show=(data:Period["orders"],key:typeof rows[number]["key"])=>{
    if(!fresh||!data?.denominator)return "未核实";
    return key==="rate" ? data.rate+"%" : data[key].toLocaleString("zh-CN");
  };
  return <section className="reading-advice-list" aria-labelledby="archive-impact-heading">
    <h4 id="archive-impact-heading">更新前核对 · 订单影响</h4>
    <p>下表按订单号去重试算。保留所选上期原件和已有人工判断，不覆盖原方案；确认只针对当前字段、范围和附件，不会立即生成报告。</p>
    <table className="archive-impact">
      <thead><tr><th scope="col">已读明细</th><th scope="col">归档期 {archive.month}</th><th scope="col">续做期 {archive.next_month}</th></tr></thead>
      <tbody>{rows.map(({label,key})=><tr key={key}><th scope="row">{label}</th><td>{show(prior,key)}</td><td>{show(current,key)}</td></tr>)}</tbody>
    </table>
    {!fresh ? <p>字段、期间或附件已变化，请重新试算后再确认。</p>
      : !prior?.denominator || !current?.denominator ? <p>缺少可核实的两期订单明细，不计算环比。</p>
      : !sameScope ? <p>两期登记的范围不同，不计算环比。</p>
      : comparable && current?.mom ? <p>投诉率变化：{current.mom} 个百分点</p> : null}
    <p>首次响应时限与回访满意度不在本次订单试算中，需另核依据。</p>
  </section>;
}

export default function ReadingTrial({draft,close}: {draft:Draft;close:()=>void}) {
  const [review,setReview]=useState<Review>();
  const [fields,setFields]=useState<Fields>({order:"",status:"",complaint:"",cancelled:"取消",flagged:"是"});
  const [dirty,setDirty]=useState(false);
  const [busy,setBusy]=useState(true);
  const [error,setError]=useState("");
  const [conflict,setConflict]=useState(false);
  const endpoint="/api/report-reviews/"+draft.id+"/trial";
  async function request(method:string,body?:object) {
    setBusy(true);setError("");
    try {
      const r=await fetch(endpoint,{method,...body ? {headers:{"Content-Type":"application/json"},body:JSON.stringify(body)} : {}});
      if(r.status===409)setConflict(true);
      if(!r.ok)throw new Error(await r.text());
      const next:Review=await r.json();
      setReview(next);setConflict(false);setDirty(false);
      setFields(next.fields || {order:next.suggested.order||"",status:next.suggested.status||"",complaint:next.suggested.complaint||"",cancelled:"取消",flagged:"是"});
    } catch(e){setError(humanError(e));}
    finally{setBusy(false);}
  }
  useEffect(()=>{void request("GET");},[endpoint]);
  function update(key:keyof Fields,value:string) {
    setFields(old=>({...old,[key]:value}));setDirty(true);
  }
  function decide(model:Choice) {
    if(review)void request("PUT",{model,revision:review.revision});
  }
  const periods=review?.periods||[];
  const pendingMonth=draft.archive?.next_month;
  const confirmable=periods.filter(p=>!pendingMonth || p.month===pendingMonth);
  const hasAll=(model:"orders"|"rows")=>confirmable.length>0 && confirmable.every(p=>!!p[model]?.denominator);
  return <section className="reading-fragments" aria-label="投诉率口径试算">
    <Space wrap>
      <Button disabled={busy} onClick={()=>{if(!dirty||window.confirm("字段改动还没试算，返回会丢弃。继续？"))close();}}>返回原文核对</Button>
      {review && <Button type="primary" loading={busy} disabled={conflict || cols.some(k=>!fields[k]) || !fields.cancelled.trim()||!fields.flagged.trim()}
        onClick={()=>request("POST",{...fields,revision:review.revision})}>按真实附件试算</Button>}
      {(conflict || (!review&&error))&&<Button disabled={busy} onClick={()=>request("GET")}>读取最新版本</Button>}
    </Space>
    <p>先排除状态等于取消值的行，再比较按有效订单去重与按有效明细行计算。投诉标记等于指定值才算投诉；其他非空标记不计。试算不改原件、不写入正式方案</p>
    {pendingMonth&&<p>仅确认 {pendingMonth} 的本期口径。上期原件作为参考，缺少可核查基期时不算环比。</p>}
    {error&&<Alert type="error" showIcon title={error}/>}
    <Spin spinning={busy}>
      {review&&<>
        {!review.columns.length&&<p>请先在“按期间配对材料”中选择明细。</p>}
        <Space wrap>
          {cols.map(k=><label key={k}>{labels[k]} <Select value={fields[k]||undefined} placeholder="请选择"
            aria-label={labels[k]} style={{minWidth:125}} onChange={v=>update(k,v)}
            options={review.columns.map(c=>({value:c,label:c}))}/></label>)}
        </Space>
        <div className="trial-flags">
          <label>取消对应值 <Input aria-label="取消对应值" value={fields.cancelled} maxLength={80} onChange={e=>update("cancelled",e.target.value)}/></label>
          <label>投诉对应值 <Input aria-label="投诉对应值" value={fields.flagged} maxLength={80} onChange={e=>update("flagged",e.target.value)}/></label>
        </div>
        {draft.archive&&<ArchiveImpact draft={draft} review={review} dirty={dirty}/>}
        {periods.length>0&&<>
          <h4>{review.stale ? "材料已变化，试算待复核" : "口径状态："+names[review.decision||"pending"]}</h4>
          {dirty&&<Alert type="info" title="字段已改；下方仍是上次试算，需重跑后再确认"/>}
          <Space wrap>
            {(["orders","rows"] as const).map(m=><Button key={m} disabled={busy||dirty||review.stale||conflict||!hasAll(m)}
              onClick={()=>decide(m)}>确认{names[m]}</Button>)}
            <Button disabled={busy||review.stale||conflict||dirty} onClick={()=>decide("skip")}>暂时跳过口径</Button>
            {review.decision!=="pending"&&<Button disabled={busy||review.stale||conflict||dirty} onClick={()=>decide("pending")}>撤回口径决定</Button>}
          </Space>
          <div className="trial-periods">
            {periods.map(p=><article data-trial-month={p.month} key={p.month}>
              <h4>{p.month} · {p.source||(p.month===pendingMonth?"本期待生成":"未配对成稿")}</h4>
              <p>原件投诉率：{p.source_rate?p.source_rate+"%":"未识别到唯一口径"}</p>
              <p>读取 {p.input_rows?.toLocaleString("zh-CN")} 行，排除取消 {p.cancelled_rows?.toLocaleString("zh-CN")} 行，重复有效明细 {p.duplicate_valid_rows?.toLocaleString("zh-CN")} 行</p>
              {p.tables?.length ? <details><summary>明细来源 · {p.tables.length} 张表</summary><ul>{p.tables.map(t=><li key={t}>{t}</li>)}</ul></details> : null}
              {p.issues?.length ? <Alert showIcon type="warning" title={p.issues.join("；")}/> : null}
              <div className="trial-models"><Result period={p} k="orders" showDelta={!draft.archive}/><Result period={p} k="rows" showDelta={!draft.archive}/></div>
            </article>)}
          </div>
        </>}
      </>}
    </Spin>
  </section>;
}
