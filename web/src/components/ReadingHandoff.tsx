import { useEffect,useState } from "react";
import { Alert,Button,Checkbox,Input,Select,Space,Spin } from "antd";
import { humanError } from "../api";
import type { components } from "../api-types.gen";
import ReadingArchiveImpact, { type ArchiveImpactItem } from "./ReadingArchiveImpact";

type Draft=components["schemas"]["ReportReview"];
type Review=components["schemas"]["HandoffReview"];
type Created=components["schemas"]["HandoffCreated"];
type Bindings=NonNullable<components["schemas"]["HandoffRequest"]["bindings"]>;
const numeric=[{value:"valid",label:"本期有效订单数"},{value:"complaints",label:"本期投诉单数"},{value:"rate",label:"本期投诉率"}] as const;

export default function ReadingHandoff({draft,close,open,inspect,showChecks=false}:{draft:Draft;close:()=>void;open:(profile:string)=>void;inspect:(item:ArchiveImpactItem)=>void;showChecks?:boolean}) {
  const [review,setReview]=useState<Review>();
  const [title,setTitle]=useState(draft.name.replace(/\.[^.]+$/,""));
  const [month,setMonth]=useState("");
  const [date,setDate]=useState("");
  const [keep,setKeep]=useState(false);
  const [stores,setStores]=useState(false);
  const [trend,setTrend]=useState(false);
  const [judgments,setJudgments]=useState(false);
  const [bindings,setBindings]=useState<Bindings>({});
  const [staticEvidence,setStaticEvidence]=useState<Record<number,string>>({});
  const [busy,setBusy]=useState(true);
  const [error,setError]=useState("");
  const [conflict,setConflict]=useState(false);
  const [checking,setChecking]=useState(showChecks);
  const endpoint="/api/report-reviews/"+draft.id+"/handoff";
  async function refresh() {
    setBusy(true);setError("");
    try{
      const r=await fetch(endpoint);
      if(!r.ok)throw new Error(await r.text());
      const next:Review=await r.json();
      setReview(next);setConflict(false);setBindings({});setStores(false);setTrend(false);setJudgments(false);setStaticEvidence({});
      const first=next.periods[0]||"";
      const dates=next.date_fields_by_period?.[first] ?? [];
      setMonth(first);setDate(dates.length===1?dates[0]:"");
    }catch(e){setError(humanError(e));}finally{setBusy(false);}
  }
  useEffect(()=>{void refresh();},[endpoint]);
  async function create() {
    if(!review)return;
    setBusy(true);setError("");
    try{
      const r=await fetch(endpoint,{method:"POST",headers:{"Content-Type":"application/json"},
        body:JSON.stringify({revision:review.revision,title:title.trim(),month,date_field:date,keep_static:keep,include_stores:stores,include_trend:trend,include_judgments:judgments&&keep,bindings,static_evidence:staticEvidence})});
      if(r.status===409)setConflict(true);
      if(!r.ok)throw new Error(await r.text());
      const result:Created=await r.json();
      open(result.profile);
    }catch(e){setError(humanError(e));}finally{setBusy(false);}
  }
  const mapped=new Set((review?.fragments||[]).filter(f=>!!bindings[f.id]).map(f=>draft.blocks[f.block].position));
  const remaining=review?.static_positions.filter(position=>!mapped.has(position)).length||0;
  const retained=Object.keys(staticEvidence).length;
  const rasterCount=Object.values(staticEvidence).filter(value=>value!=="text").length;
  const requiresStatic=!!(remaining || retained);
  const dates=review?.date_fields_by_period?.[month] ?? [];
  const mappedFields=review?.fields_by_period?.[month];
  const storeReady=review?.stores_ready && review.stores_month===month;
  return <section className="reading-fragments" aria-label="交接到常规方案">
    <Space wrap>
      <Button disabled={busy} onClick={close}>返回原文核对</Button>
      {review?.profile ? <Button type="primary" onClick={()=>open(review.profile!)}>打开已创建的方案</Button> :
        <Button type="primary" loading={busy} disabled={busy||!review?.ready||!month||!date||!title.trim()||conflict||(requiresStatic&&!keep)||rasterCount>8}
          onClick={create}>创建独立方案并打开</Button>}
      {(conflict||(!review&&error))&&<Button onClick={refresh}>读取最新版本</Button>}
    </Space>
    {draft.archive&&<div>
      <Button onClick={()=>setChecking(value=>!value)}>{checking?"收起交付核对":"查看交付核对"}</Button>
      {checking&&<ReadingArchiveImpact draft={draft.id} revision={review?.revision??draft.revision} delivery
        open={item=>{
          if(requiresStatic||stores||trend||judgments||Object.keys(bindings).length||title!==draft.name.replace(/\.[^.]+$/,"")){
            if(!window.confirm("当前交接选择尚未提交，去核对后需要重新选择。继续？"))return;
          }
          inspect(item);
        }}/>}
    </div>}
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
            onChange={m=>{setMonth(m);setStores(false);const selected=review.date_fields_by_period?.[m] ?? [];
              setDate(selected.length===1?selected[0]:"");}} options={review.periods.map(m=>({value:m,label:m}))}/></label>
          <label>订单日期列 <Select aria-label="订单日期列" style={{minWidth:145}} value={date||undefined}
            onChange={setDate} options={dates.map(c=>({value:c,label:c}))}/></label>
        </div>
        <section className="reading-advice-list" aria-label="正式取数依赖和字段">
          <h4>正式取数依赖和字段</h4>
          {mappedFields ? <p>{month} 已确认：订单号取“{mappedFields.order}”，状态取“{mappedFields.status}”，投诉标记取“{mappedFields.complaint}”。</p>
            : <p>尚未确认要接入此方案的本期字段映射。</p>}
          {month && !dates.length && <Alert type="warning" showIcon title="所选期间没有贯穿所有非空明细表的订单日期列"/>}
          <ol>{review.module_steps?.map(step=><li key={step.id}>{step.label}（{step.module}）
            {step.depends_on.length ? " · 使用前一步结果" : ""}</li>)}</ol>
          <p>只把所选期间的已确认字段用于正式方案。历史材料不成为下期数据，下期文件须符合这个方案的字段映射。</p>
        </section>
        <div className="reading-advice-list">
          <h4>可选的正式门店表与趋势</h4>
          <Checkbox checked={stores} disabled={!storeReady} onChange={e=>setStores(e.target.checked)}>让门店排行按本期明细重排</Checkbox>
          {!storeReady&&<p>先确认未过期的门店重排，且订单号、状态和取消值须与投诉率试算一致。</p>}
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
        {!!review.static_sources?.length && <section className="reading-advice-list" aria-label="保留历史图像和复杂对象">
          <h4>保留历史图像和复杂对象</h4>
          <p>仅复制明确选中的有界本地图片或纯文字摘录。外链、脚本、未识别对象不会执行；字体、分页和复杂排版不会复刻。</p>
          {review.static_sources.map(item=><article key={item.index}>
            <small>{item.position} · {item.kind}</small>
            <p>{draft.blocks[item.index].text.slice(0,180)}{item.limitation && " · "+item.limitation}</p>
            <select aria-label={`历史证据 ${item.position} · ${item.kind}`}
              value={staticEvidence[item.index] ?? ""} onChange={event=>{
                const value=event.currentTarget.value;
                setStaticEvidence(old=>{
                  const next={...old};if(value)next[item.index]=value;else delete next[item.index];return next;
                });
              }}>
              <option value="">不复制该对象</option>
              <option value="text">保留纯文字摘录（未核实）</option>
              {item.image && <option value="image">保留原文内嵌图片</option>}
              {(review.static_attachments ?? []).map(a=><option key={a.id} value={a.id}>使用本草稿补图：{a.name}</option>)}
            </select>
          </article>)}
          {rasterCount>8 && <Alert type="warning" title="一份正式方案最多保留 8 张历史静态图片"/>}
        </section>}
        {!!(requiresStatic||review.judgment_count)&&<>
          <Checkbox checked={keep} onChange={e=>setKeep(e.target.checked)}>
            {requiresStatic ? "明确保留已确认正文或所选证据为历史静态参考" : "允许保留固定历史参考"}
          </Checkbox>
          {!!remaining&&<p>已确认的标题按原文两级映射为可编辑的章、节；更深的标题保留原等级和位置，以正文块呈现。图题与表注独立标注。只交接上面明确选择的图片；其他原图仍在核对草稿。</p>}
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
