import { useEffect,useState } from "react";
import { Alert,Button,Checkbox,Input,Select,Space,Spin } from "antd";
import { humanError } from "../api";
import type { components } from "../api-types.gen";

type Draft=components["schemas"]["ReportReview"];
type Review=components["schemas"]["HandoffReview"];
type Created=components["schemas"]["HandoffCreated"];
type Bindings=NonNullable<components["schemas"]["HandoffRequest"]["bindings"]>;
const numeric=[{value:"valid",label:"本期有效订单数"},{value:"complaints",label:"本期投诉单数"},{value:"rate",label:"本期投诉率"}] as const;

export default function ReadingHandoff({draft,close,open}:{draft:Draft;close:()=>void;open:(profile:string)=>void}) {
  const [review,setReview]=useState<Review>();
  const [title,setTitle]=useState(draft.name.replace(/\.[^.]+$/,""));
  const [month,setMonth]=useState("");
  const [date,setDate]=useState("");
  const [keep,setKeep]=useState(false);
  const [stores,setStores]=useState(false);
  const [trend,setTrend]=useState(false);
  const [judgments,setJudgments]=useState(false);
  const [bindings,setBindings]=useState<Bindings>({});
  const [busy,setBusy]=useState(true);
  const [error,setError]=useState("");
  const [conflict,setConflict]=useState(false);
  const endpoint="/api/report-reviews/"+draft.id+"/handoff";
  async function refresh() {
    setBusy(true);setError("");
    try{
      const r=await fetch(endpoint);
      if(!r.ok)throw new Error(await r.text());
      const next:Review=await r.json();
      setReview(next);setConflict(false);setBindings({});setStores(false);setTrend(false);setJudgments(false);
      setMonth(next.periods[0]||"");setDate(next.date_fields.length===1?next.date_fields[0]:"");
    }catch(e){setError(humanError(e));}finally{setBusy(false);}
  }
  useEffect(()=>{void refresh();},[endpoint]);
  async function create() {
    if(!review)return;
    setBusy(true);setError("");
    try{
      const r=await fetch(endpoint,{method:"POST",headers:{"Content-Type":"application/json"},
        body:JSON.stringify({revision:review.revision,title:title.trim(),month,date_field:date,keep_static:keep,include_stores:stores,include_trend:trend,include_judgments:judgments&&keep,bindings})});
      if(r.status===409)setConflict(true);
      if(!r.ok)throw new Error(await r.text());
      const result:Created=await r.json();
      open(result.profile);
    }catch(e){setError(humanError(e));}finally{setBusy(false);}
  }
  const mapped=new Set((review?.fragments||[]).filter(f=>!!bindings[f.id]).map(f=>draft.blocks[f.block].position));
  const remaining=review?.static_positions.filter(position=>!mapped.has(position)).length||0;
  return <section className="reading-fragments" aria-label="交接到常规方案">
    <Space wrap>
      <Button disabled={busy} onClick={close}>返回原文核对</Button>
      {review?.profile ? <Button type="primary" onClick={()=>open(review.profile!)}>打开已创建的方案</Button> :
        <Button type="primary" loading={busy} disabled={busy||!review?.ready||!month||!date||!title.trim()||conflict||(!!remaining&&!keep)}
          onClick={create}>创建独立方案并打开</Button>}
      {(conflict||(!review&&error))&&<Button onClick={refresh}>读取最新版本</Button>}
    </Space>
    <p>创建独立的本地方案，不会改写原报告或其他方案。正式指标来自确认过的本地明细和统计口径。</p>
    {error&&<Alert showIcon type="error" title={error}/>}
    <Spin spinning={busy}>
      {review&&<>
        {!review.ready&&!review.profile&&<Alert type="info" showIcon title="尚未完成动态口径"
          description={draft.archive
            ? "先添加 "+draft.archive.next_month+" 的原始订单，完成试算并确认按订单号去重。归档原件仍保留在上期。"
            : "先配对本报告与同期原始订单，完成试算，并明确确认按订单号去重；其他口径暂不自动生成。"}/>}
        <div className="store-settings">
          <label>独立方案标题 <Input aria-label="独立方案标题" value={title} maxLength={120} onChange={e=>setTitle(e.target.value)}/></label>
          <label>首次真实数据期间 <Select aria-label="首次真实数据期间" style={{minWidth:160}} value={month||undefined}
            onChange={setMonth} options={review.periods.map(m=>({value:m,label:m}))}/></label>
          <label>订单日期列 <Select aria-label="订单日期列" style={{minWidth:145}} value={date||undefined}
            onChange={setDate} options={review.date_fields.map(c=>({value:c,label:c}))}/></label>
        </div>
        <div className="reading-advice-list">
          <h4>可选的正式门店表与趋势</h4>
          <Checkbox checked={stores} disabled={!review.stores_ready} onChange={e=>setStores(e.target.checked)}>让门店排行按本期明细重排</Checkbox>
          {!review.stores_ready&&<p>先确认未过期的门店重排，且订单号、状态和取消值须与投诉率试算一致。</p>}
          <Checkbox checked={trend} disabled={!review.trend_ready} onChange={e=>setTrend(e.target.checked)}>让月度投诉率趋势随本期明细更新</Checkbox>
          {!review.trend_ready&&<p>先在历史趋势里确认由同口径试算构建的序列。只读截图或原表不冒充本期图。</p>}
        </div>
        <p>未确认 {review.pending} 项不会进入方案；没有勾选的视图不会自动转换。</p>
        {!!review.fragments?.length&&<section className="reading-advice-list" aria-label="已确认片段的动态指标映射">
          <h4>把已确认的原文片段接入本期指标</h4>
          <p>只替换所选位置；未绑定的历史值不会被同值覆盖。月份取本期有效明细；日期无法核清时明确标出。</p>
          {review.fragments.map((f,i)=><article key={f.id}>
            <small>{draft.blocks[f.block].position} · 片段 {i+1} · {f.source}</small>
            <p>{f.context}</p>
            <label>原值 {f.original} <Select aria-label={"片段 "+(i+1)+" 的正式绑定"} allowClear
              value={bindings[f.id]} style={{minWidth:164}} placeholder="不绑定"
              options={f.kind==="period"?[{value:"period",label:"用本期实际月份"}]:[...numeric]}
              onChange={value=>setBindings(old=>{
                const next={...old}; if(value)next[f.id]=value;else delete next[f.id];return next;
              })}/></label>
          </article>)}
        </section>}
        {!!(remaining||review.judgment_count)&&<>
          <Checkbox checked={keep} onChange={e=>setKeep(e.target.checked)}>
            {remaining ? "明确保留已确认正文为历史静态参考（"+remaining+" 项）" : "允许保留固定历史参考"}
          </Checkbox>
          {!!remaining&&<p>已确认的标题按原文两级映射为可编辑的章、节；更深的标题保留原等级和位置，以正文块呈现。图题仍标为历史图题，原图留在核对草稿，不复制到成品。</p>}
        </>}
        {!!review.judgment_count && <div className="reading-advice-list">
          <Checkbox checked={judgments&&keep} disabled={!keep} onChange={e=>setJudgments(e.target.checked)}>
            随成品保留 {review.judgment_count} 条本期人工决定
          </Checkbox>
          <p>只带走未过期、已确认原话对应的做法和说明。带原月份的固定快照，重跑仍保留，不是本期结果或以后规则。不带入被拒绝的建议。</p>
        </div>}
      </>}
    </Spin>
  </section>;
}
