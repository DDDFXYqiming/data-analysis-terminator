import { useEffect,useState } from "react";
import { Alert,Button,Input,Select,Space,Spin } from "antd";
import { humanError } from "../api";
import type { components } from "../api-types.gen";
type Draft=components["schemas"]["ReportReview"];
type Review=components["schemas"]["StoreReview"];
type Mapping=components["schemas"]["StoreMapping"];
type Store=components["schemas"]["StoreRow"];
type Sort=NonNullable<components["schemas"]["StoreRun"]["sort"]>;
const oldLabels={store:"原表门店列",orders:"原表有效订单列",days:"原表营业天数列"} as const;
const dataLabels={store:"明细门店列",order:"明细订单号列",status:"明细订单状态列",days:"明细营业天数列"} as const;
const selection={original:"保留原表",computed:"采用重排",pending:"待确认"} as const;

function Preview({rows,title,total}:{rows:Store[];title:string;total:number}) {
  return <section className="store-preview" aria-label={title}>
    <h4>{title}</h4>
    <div className="reading-table"><table>
      <thead><tr><th scope="col">顺序</th><th scope="col">门店</th><th scope="col">有效订单</th><th scope="col">营业天数</th></tr></thead>
      <tbody>{rows.map((r,i)=><tr key={r.name}><td>{i+1}</td><td>{r.name}</td><td>{r.orders.toLocaleString("zh-CN")}</td><td>{r.days}</td></tr>)}</tbody>
    </table></div>
    <p>门店明细合计：{total.toLocaleString("zh-CN")} · {rows.length} 家</p>
  </section>;
}
export default function ReadingStores({draft,close}:{draft:Draft;close:()=>void}) {
  const endpoint="/api/report-reviews/"+draft.id+"/stores";
  const [review,setReview]=useState<Review>();
  const [source,setSource]=useState<number>();
  const [columns,setColumns]=useState<Record<string,number>>({});
  const [mapping,setMapping]=useState<Mapping>({store:"",order:"",status:"",days:"",cancelled:"取消"});
  const [initialMonth,setInitialMonth]=useState("");
  const [month,setMonth]=useState("");
  const [sort,setSort]=useState<Sort>("orders");
  const [dirty,setDirty]=useState(false);
  const [busy,setBusy]=useState(true);
  const [error,setError]=useState("");
  const [conflict,setConflict]=useState(false);
  async function request(method:string,body?:object) {
    setBusy(true);setError("");
    try{
      const r=await fetch(endpoint,{method,...(body?{headers:{"Content-Type":"application/json"},body:JSON.stringify(body)}:{})});
      if(r.status===409)setConflict(true);
      if(!r.ok)throw new Error(await r.text());
      const result:Review=await r.json();
      setReview(result);setConflict(false);setDirty(false);
      const auto=result.sources.find(s=>Object.keys(s.suggested).length===3)||result.sources[0];
      setSource(result.config?.original??auto?.index);
      setColumns(result.config?.original_columns||auto?.suggested||{});
      setInitialMonth(result.config?.original_month||(draft.suggested_months.length===1?draft.suggested_months[0]:""));
      setMonth(result.config?.month||"");
      setSort(result.config?.sort||"orders");
      setMapping(result.config?.mapping||{store:result.suggested.store||"",order:result.suggested.order||"",days:result.suggested.days||"",status:result.suggested.status||"",cancelled:"取消"});
    }catch(e){setError(humanError(e));}finally{setBusy(false);}
  }
  useEffect(()=>{void request("GET");},[endpoint]);
  const selected=review?.sources.find(s=>s.index===source);
  const o=review?.outcome;
  const oldReady=source!==undefined&&Object.keys(oldLabels).every(k=>columns[k]!==undefined)&&initialMonth;
  const dataReady=!month||Object.values(mapping).every(v=>v.trim());
  function run() {
    if(review&&oldReady)void request("POST",{revision:review.revision,original:source,original_columns:columns,
      original_month:initialMonth,month,mapping:month?mapping:null,sort});
  }
  function adopt(choice:"original"|"computed"|"pending") {
    if(review)void request("PUT",{revision:review.revision,choice});
  }
  return <section className="reading-fragments" aria-label="门店表核对">
    <Space wrap>
      <Button disabled={busy} onClick={()=>{if(!dirty||window.confirm("尚未试算，离开会丢弃未提交映射。继续？"))close();}}>返回原文核对</Button>
      {review&&<Button type="primary" loading={busy} disabled={!oldReady||!dataReady||conflict} onClick={run}>核对并预览门店表</Button>}
      {(conflict||(!review&&error))&&<Button disabled={busy} onClick={()=>request("GET")}>读取最新版本</Button>}
    </Space>
    <p>原表按原顺序，合计和表注单列。重排按明确映射的有效订单号去重，不自动设前四名、营业天数门槛或其他排名规则。</p>
    {error&&<Alert showIcon type="error" title={error}/>}
    <Spin spinning={busy}>
      {review&&<>
        {!review.sources.length ? <p>本报告没有可核对的原表。请补充可读表格。</p> : <div className="store-settings">
          <Select aria-label="选择历史门店表" style={{minWidth:220}} value={source} onChange={id=>{
            setSource(id);setColumns(review.sources.find(s=>s.index===id)?.suggested||{});setDirty(true);
          }} options={review.sources.map(s=>({value:s.index,label:s.position+" · "+s.headers.join(" / ")}))}/>
          <label>原表所属月份 <input type="month" aria-label="原表所属月份" value={initialMonth} onChange={e=>{setInitialMonth(e.target.value);setDirty(true);}}/></label>
          {Object.entries(oldLabels).map(([k,label])=><label key={k}>{label} <Select aria-label={label} value={columns[k]} style={{minWidth:120}}
            onChange={i=>{setColumns(c=>({...c,[k]:i}));setDirty(true);}}
            options={selected?.headers.map((h,i)=>({value:i,label:(i+1)+" · "+h}))}/></label>)}
          <label>重排所用月份 <Select aria-label="重排所用月份" value={month} style={{minWidth:150}}
            onChange={m=>{setMonth(m);setDirty(true);}} options={[{value:"",label:"仅核对历史原表"},...review.periods.map(p=>({value:p,label:p}))]}/></label>
          {month&&<>
            {Object.entries(dataLabels).map(([name,label])=>{
              const k=name as keyof Mapping;
              return <label key={k}>{label} <Select aria-label={label} style={{minWidth:125}} value={mapping[k]||undefined}
                options={review.columns.map(c=>({value:c,label:c}))}
                onChange={v=>{setMapping(m=>({...m,[k]:v}));setDirty(true);}}/></label>;
            })}
            <label>取消对应值<Input aria-label="取消对应值" value={mapping.cancelled} maxLength={80}
              onChange={e=>{setMapping(m=>({...m,cancelled:e.target.value}));setDirty(true);}}/></label>
            <label>重排方式 <Select aria-label="重排方式" value={sort} style={{minWidth:140}} onChange={v=>{setSort(v);setDirty(true);}}
              options={[{value:"orders",label:"有效订单降序"},{value:"days",label:"营业天数降序"},{value:"store",label:"门店名顺序"}]}/></label>
          </>}
        </div>}
        {o&&<>
          <h4>当前决定：{review.stale&&review.adopted==="computed" ? "附件变化，待复核" : selection[review.adopted||"pending"]}</h4>
          {dirty&&<Alert type="info" title="字段或排序有修改，下方仍是上次预览。"/>}
          <Space wrap>
            <Button disabled={busy||dirty||conflict} onClick={()=>adopt("original")}>确认保留原表</Button>
            <Button disabled={busy||dirty||conflict||review.stale||!o.computed?.length||!!o.issues?.length} onClick={()=>adopt("computed")}>确认采用重排</Button>
            {review.adopted!=="pending"&&<Button disabled={busy||conflict||dirty} onClick={()=>adopt("pending")}>撤回决定</Button>}
          </Space>
          <div className="trial-models">
            <div>
              <Preview title="原件门店顺序" rows={o.original.rows} total={o.original.orders}/>
              {!!o.original.totals.length&&<p>原表合计或小计：{o.original.totals.map(t=>t.filter(Boolean).join(" / ")).join("；")}</p>}
              {!!o.original.footnotes.length&&<p>原表注：{o.original.footnotes.join("；")}</p>}
            </div>
            <div>
              {!!o.issues?.length&&<Alert showIcon type="warning" title={o.issues.join("；")}/>}
              {!!o.computed?.length&&<Preview title={"按 "+review.config?.month+" 明细重排"} rows={o.computed} total={o.total||0}/>}
              {!!o.facts?.length&&<p>明细来源：{o.facts.join("、")} · 读入 {o.read?.toLocaleString("zh-CN")} 行</p>}
            </div>
          </div>
        </>}
      </>}
    </Spin>
  </section>;
}
