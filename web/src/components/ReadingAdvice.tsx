import { useEffect, useState } from "react";
import { Alert, Button, Input, Select, Space, Spin } from "antd";
import type { components } from "../api-types.gen";
import { humanError } from "../api";
import ReadingJudgment from "./ReadingJudgment";

type Draft = components["schemas"]["ReportReview"];
type Review = components["schemas"]["AdviceReview"];
type RecordEdit = components["schemas"]["AdviceRecord"];
const labels={unknown:"来源未核实",human:"原报告人工判断",model:"原报告模型文字",mixed:"人机协作文字"} as const;
const actions={retain:"保留本期原话并提醒复核",requirement:"另存为待确认分析要求",skip:"暂时跳过"} as const;

export default function ReadingAdvice({draft,close}: {draft:Draft;close:()=>void}) {
  const choices=draft.blocks.flatMap((b,i)=>b.rows.length || b.image || b.note || b.kind==="代码示例" ? [] : [{value:i,label:b.position+" · "+b.text.slice(0,60)}]);
  const preferred=choices.find(i=>/开业未满|持续跟踪|建议/.test(draft.blocks[i.value].text)&&!draft.blocks[i.value].level)?.value;
  const [source,setSource]=useState<number|undefined>(preferred ?? choices[0]?.value);
  const [review,setReview]=useState<Review>();
  const [edits,setEdits]=useState<Record<number,RecordEdit>>({});
  const [month,setMonth]=useState("");
  const [busy,setBusy]=useState(true);
  const [error,setError]=useState("");
  const [conflict,setConflict]=useState(false);
  const endpoint="/api/report-reviews/"+draft.id+"/advice";
  async function read() {
    setBusy(true);setError("");
    try {
      const r=await fetch(endpoint);
      if (!r.ok) throw new Error(await r.text());
      setReview(await r.json());setConflict(false);setEdits({});
    } catch(e) {setError(humanError(e));}
    finally {setBusy(false);}
  }
  useEffect(()=>{void read();},[endpoint]);
  const current:RecordEdit|undefined = source===undefined ? undefined : edits[source] || review?.records[source] || {
    action:"retain",author:"unknown",month:draft.suggested_months.length===1 ? draft.suggested_months[0] : "",
  };
  function change(patch:Partial<RecordEdit>) {
    if (source!==undefined && current) setEdits(old=>({...old,[source]:{...current,...patch}}));
  }
  async function save() {
    if (!review || !current || source===undefined) return;
    setBusy(true);setError("");
    try {
      const r=await fetch(endpoint+"/"+source,{method:"PUT",headers:{"Content-Type":"application/json"},
        body:JSON.stringify({...current,revision:review.revision})});
      if (r.status===409) setConflict(true);
      if (!r.ok) throw new Error(await r.text());
      setReview(await r.json());
      setEdits(old=>Object.fromEntries(Object.entries(old).filter(([key])=>key!==String(source))));
    } catch(e) {setError(humanError(e));}
    finally {setBusy(false);}
  }
  const unsaved=Object.keys(edits).length>0;
  const showing=month || current?.review_month || "";
  return <section className="reading-fragments" aria-label="经营建议复核">
    <Space wrap>
      <Button disabled={busy} onClick={()=>{if(!unsaved||window.confirm("未保存的经营建议会丢失。继续？"))close();}}>返回原文核对</Button>
      {conflict && <Button disabled={busy} onClick={()=>{if(window.confirm("读取最新决定会丢弃未保存内容。继续？"))void read();}}>读取最新版本</Button>}
      {!review && error && <Button onClick={read}>重新读取</Button>}
    </Space>
    <p>保留的判断仅属于原报告期间。提炼出的要求只留在草稿，未采纳前不会执行或修改排名</p>
    {error && <Alert type="error" showIcon title={error}/>}
    <Spin spinning={busy}>
      {review && <Space direction="vertical" style={{width:"100%"}}>
        <label>切换查看月份 <input type="month" aria-label="切换查看月份" value={month} onChange={e=>setMonth(e.target.value)}/></label>
        {showing && <section className="reading-advice-list" aria-label="该期待复核">
          <h4>{showing} · 复核提醒</h4>
          {Object.entries(review.records).filter(([,record])=>record.action==="retain" && showing>record.month).map(([id,record])=>
            <article key={id}>
              <strong>待复核 · 原话仅适用于 {record.month}</strong>
              <p>历史原话：{draft.blocks[+id].text}</p>
              {record.review_month===showing && record.review_evidence && <p>该期人工记录的依据：{record.review_evidence}</p>}
              <Button type="link" onClick={()=>setSource(+id)}>查看原文与依据</Button>
            </article>)}
        </section>}
        {Object.values(review.records).some(r=>r.action==="requirement") && <section className="reading-advice-list" aria-label="待确认分析要求清单">
          <h4>待确认分析要求 · 不执行</h4>
          {Object.entries(review.records).filter(([,r])=>r.action==="requirement").map(([id,r])=>
            <article key={id}><p>{r.requirement}</p><Button type="link" onClick={()=>setSource(+id)}>查看来源</Button></article>)}
        </section>}
        <Select aria-label="选择原话" showSearch optionFilterProp="label" value={source} options={choices} onChange={setSource}/>
        {source!==undefined && current && <div className="reading-advice-form">
          <h4>{draft.blocks[source].position} · 历史原话</h4>
          <p>{draft.blocks[source].text}</p>
          <Space wrap>
            <label>原话所属月份 <input type="month" aria-label="原话所属月份" value={current.month}
              onChange={e=>change({month:e.target.value})}/></label>
            <Select aria-label="作者性质" value={current.author||"unknown"} onChange={author=>change({author})}
              options={Object.entries(labels).map(([value,label])=>({value,label}))}/>
            <Select aria-label="处理方式" value={current.action} onChange={action=>change({action})}
              options={Object.entries(actions).map(([value,label])=>({value,label}))}/>
          </Space>
          <p>关联证据位置</p>
          <Select allowClear style={{maxWidth:"100%",minWidth:210}} aria-label="关联证据位置" value={current.evidence ?? undefined}
            options={draft.blocks.map((b,i)=>({value:i,label:b.position+" · "+b.text.slice(0,42)}))}
            onChange={evidence=>change({evidence:evidence ?? null})}/>
          {current.action==="requirement" && <label>待确认分析要求<Input.TextArea aria-label="待确认分析要求"
            placeholder="只写下持续需要做的分析，不会自动执行" value={current.requirement||""} maxLength={800}
            onChange={e=>change({requirement:e.target.value})}/></label>}
          {current.action==="retain" && <>
            <p><label>复核月份 <input type="month" aria-label="复核月份" value={current.review_month||""}
              onChange={e=>change({review_month:e.target.value})}/></label></p>
            <label>该期人工依据<Input.TextArea aria-label="该期人工依据" value={current.review_evidence||""} maxLength={800}
              onChange={e=>change({review_evidence:e.target.value})}/></label>
          </>}
          <p>状态：{review.records[source] ? actions[review.records[source].action] : "未登记"}</p>
          <Button loading={busy} type="primary" disabled={conflict || !current.month} onClick={save}>保存经营建议核对</Button>
          {draft.archive && review.records[source]?.action==="retain" &&
            <ReadingJudgment key={source} endpoint={endpoint+"/"+source+"/judgment"} review={review} source={source}
              original={draft.blocks[source].text} author={labels[review.records[source].author||"unknown"]}
              refresh={setReview} disabled={!!edits[source]||busy}/>}
        </div>}
      </Space>}
    </Spin>
  </section>;
}
