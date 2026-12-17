import { useEffect, useState } from "react";
import { Alert, Button, Checkbox, Input, Select, Space, Spin } from "antd";
import type { components } from "../api-types.gen";
import { humanError } from "../api";
type Review = components["schemas"]["FragmentReview"];
type Plan = Required<Pick<Review, "revision" | "decisions" | "next_month" | "values">>;
type Source = components["schemas"]["ReportReview"];
type Fragment = components["schemas"]["Fragment"];
const kinds = {fixed:"固定文字",period:"报告期间",metric:"结果引用",unknown:"待核实"} as const;

export default function ReadingFragments({draft,close,initialFragment}: {draft:Source;close:()=>void;initialFragment?:string}) {
  const endpoint="/api/report-reviews/"+draft.id+"/fragments";
  const [review,setReview]=useState<Review>();
  const [plan,setPlan]=useState<Plan>();
  const [selected,setSelected]=useState(initialFragment ?? "");
  const [busy,setBusy]=useState(true);
  const [error,setError]=useState("");
  const [dirty,setDirty]=useState(false);
  const [conflict,setConflict]=useState(false);

  async function refresh() {
    setBusy(true);
    setError("");
    try {
      const r=await fetch(endpoint);
      if (!r.ok) throw new Error(await r.text());
      const next:Review=await r.json();
      setReview(next);
      const {revision,decisions={},next_month="",values={}}=next;
      setPlan({revision,decisions,next_month,values});
      setSelected(current=>next.candidates.some(f=>f.id===current)?current:next.candidates[0]?.id||"");
      setDirty(false);
      setConflict(false);
    } catch(e) {setError(humanError(e));}
    finally {setBusy(false);}
  }
  useEffect(()=>{void refresh();},[endpoint]);

  function change(patch:Partial<Plan>) {
    setPlan(v=>v ? {...v,...patch} : v);setDirty(true);
  }
  async function save() {
    if (!plan) return;
    setBusy(true);
    setError("");
    try {
      const r=await fetch(endpoint,{method:"PUT",headers:{"Content-Type":"application/json"},body:JSON.stringify(plan)});
      if (r.status===409) setConflict(true);
      if (!r.ok) throw new Error(await r.text());
      const next:Review=await r.json();
      setReview(next);
      const {revision,decisions={},next_month="",values={}}=next;
      setPlan({revision,decisions,next_month,values});
      setDirty(false);
    } catch(e) {setError(humanError(e));}
    finally {setBusy(false);}
  }
  function leave() {
    if (!dirty || window.confirm("还有未保存的片段决定，仍要返回吗？")) close();
  }
  const f=review?.candidates.find(v=>v.id===selected);
  const current=f && (plan?.decisions[f.id] || {kind:f.kind,source:f.source,confirmed:false});
  const block=f && draft.blocks[f.block];
  function classify(f:Fragment,patch:Partial<NonNullable<typeof current>>) {
    if (!plan || !current) return;
    const next={...current,...patch};
    const values={...plan.values};
    if (!next.confirmed || next.kind!=="metric") delete values[f.id];
    change({decisions:{...plan.decisions,[f.id]:next},values});
  }
  return <section className="reading-fragments" aria-label="数字与期间核对">
    <Space wrap>
      <Button disabled={busy} onClick={leave}>返回原文核对</Button>
      <Button type="primary" loading={busy} disabled={!dirty || conflict} onClick={save}>保存片段并预览</Button>
      {conflict && <Button onClick={()=>{if(window.confirm("读取最新版本会丢弃本次未提交决定。继续？")) void refresh();}}>
        读取最新版本
      </Button>}
      {!review && error && <Button onClick={refresh}>重新读取</Button>}
    </Space>
    <p>只在核对草稿中对照。下期数值是手工输入，不会自动核算或改动历史原件；未确认或未填值的片段保留历史显示</p>
    {error && <Alert type="error" title={error} showIcon/>}
    <Spin spinning={busy}>
      {review && plan && <>
        <label>对照月份 <input type="month" aria-label="对照月份" value={plan.next_month}
          onChange={e=>change({next_month:e.target.value})}/></label>
        {!review.candidates.length && <p>未找到可对照的数字或期间，原文保持不变。</p>}
        {f && block && current && <div className="fragment-grid">
          <section className="fragment-list" aria-label="片段清单">
            {review.candidates.map(c=><button key={c.id} type="button" aria-current={selected===c.id || undefined}
              className={selected===c.id?"reading-current":""} onClick={()=>setSelected(c.id)}>
              <small>{draft.blocks[c.block].position} · {kinds[plan.decisions[c.id]?.kind || c.kind]}</small>
              {c.original} {plan.decisions[c.id]?.confirmed ? " · 已确认" : ""}
            </button>)}
          </section>
          <section className="fragment-evidence">
            <h4>{block.position} · 原文片段</h4>
            <p data-evidence={f.id}>{Array.from(block.text).slice(0,f.start).join("")}
              <mark>{f.original}</mark>{Array.from(block.text).slice(f.end).join("")}</p>
            <Space wrap>
              <Select aria-label="片段类型" style={{minWidth:130}} value={current.kind}
                options={Object.entries(kinds).map(([value,label])=>({value,label}))}
                onChange={kind=>classify(f,{kind,confirmed:false})}/>
              <Checkbox checked={current.confirmed} onChange={e=>classify(f,{confirmed:e.target.checked})}>确认此片段</Checkbox>
            </Space>
            <p>原单位：{f.unit||"未标明"} · 原文建议：{f.source||"无"}</p>
            <label>含义或证据来源 <Input maxLength={160} value={current.source} aria-label="含义或证据来源"
              onChange={e=>classify(f,{source:e.target.value})}/></label>
            {current.kind==="metric"&&current.confirmed&&<label>下期对照值 <Input maxLength={36} value={plan.values[f.id]||""}
              aria-label="下期对照值" onChange={e=>change({values:{...plan.values,[f.id]:e.target.value}})}/></label>}
          </section>
          <section className="fragment-preview">
            <h4>已保存的下期对照</h4>
            <p data-projected={f.block}>{review.preview[f.block] || block.text}</p>
            {dirty && <small>修改未保存，本栏仍显示上次预览</small>}
          </section>
        </div>}
      </>}
    </Spin>
  </section>;
}
