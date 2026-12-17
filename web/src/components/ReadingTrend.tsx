import { floatingTooltip } from "../floatingTooltip";
import { useAppearance } from "../appearance";
import { skins } from "../palette";
import { useEffect,useState } from "react";
import { Alert,Button,Input,Select,Space,Spin } from "antd";
import ReactECharts from "echarts-for-react";
import { humanError } from "../api";
import type { components } from "../api-types.gen";
type Draft=components["schemas"]["ReportReview"];
type Review=components["schemas"]["TrendReview"];
type Config=components["schemas"]["TrendConfig"];
type Choice=components["schemas"]["TrendDecision"]["choice"];

export default function ReadingTrend({draft,close}:{draft:Draft;close:()=>void}) {
  const [review,setReview]=useState<Review>();
  const [plan,setPlan]=useState<Omit<Config,"revision">>({
    mode:"image",original_month:draft.suggested_months.length===1?draft.suggested_months[0]:"",month_col:0,value_col:1,title:"",unit:"",
  });
  const [dirty,setDirty]=useState(false),[busy,setBusy]=useState(true),[error,setError]=useState(""),[conflict,setConflict]=useState(false);
  const endpoint="/api/report-reviews/"+draft.id+"/trend";
  async function request(method:string,body?:object) {
    setBusy(true);setError("");
    try{
      const r=await fetch(endpoint,{method,...(body?{headers:{"Content-Type":"application/json"},body:JSON.stringify(body)}:{})});
      if(r.status===409)setConflict(true);
      if(!r.ok)throw new Error(await r.text());
      const next:Review=await r.json();
      setReview(next);setConflict(false);setDirty(false);
      if(next.config)setPlan(next.config);
      else {
        const image=next.sources.find(s=>s.kind==="image"),table=next.sources.find(s=>s.kind==="table");
        setPlan(p=>({...p,mode:image?"image":table?"table":"trial",image:image?.index,table:table?.index}));
      }
    }catch(e){setError(humanError(e));}finally{setBusy(false);}
  }
  useEffect(()=>{void request("GET");},[endpoint]);
  function change(patch:Partial<typeof plan>){setPlan(p=>({...p,...patch}));setDirty(true);}
  function choose(choice:Choice){if(review)void request("PUT",{choice,revision:review.revision});}
  const points=review?.points||[];
  const table=review?.sources.find(s=>s.kind==="table"&&s.index===plan.table);
  const image=review?.config?.image == null ? undefined : draft.blocks[review.config.image];
  const { skin } = useAppearance();
  const chartOption={
    animation:false,tooltip:floatingTooltip({trigger:"axis"}),grid:{left:65,right:22,top:18,bottom:44},
    xAxis:{type:"category",data:points.map(p=>p.month)},
    yAxis:{type:"value",name:review?.config?.unit??"",scale:true},
    series:[{name:review?.config?.title||"可核对数值",type:"line",connectNulls:false,data:points.map(p=>p.value==null?null:Number(p.value)),
      itemStyle:{color:skins[skin].primary},symbolSize:7}],
  };
  return <section className="reading-fragments" aria-label="历史趋势核对">
    <Space wrap>
      <Button disabled={busy} onClick={()=>{if(!dirty||window.confirm("未提交的映射会丢弃，继续吗？"))close();}}>返回原文核对</Button>
      {review&&<Button type="primary" loading={busy} disabled={conflict||!plan.original_month||(plan.mode==="image"&&plan.image==null)||(plan.mode==="table"&&plan.table==null)||(plan.mode==="trial"&&!review.trial_available)}
        onClick={()=>request("POST",{...plan,revision:review.revision})}>核对并预览趋势</Button>}
      {(conflict||(!review&&error))&&<Button disabled={busy} onClick={()=>request("GET")}>读取最新版本</Button>}
    </Space>
    <p>趋势只采用可核查的月度表或已确认同口径试算。图片不会反推数值，缺失月份不补零。原图始终标记为历史资料。</p>
    {error&&<Alert showIcon type="error" title={error}/>}
    <Spin spinning={busy}>
      {review&&<div className="store-settings">
        <label>原图所属月份 <input type="month" aria-label="原图所属月份" value={plan.original_month} onChange={e=>change({original_month:e.target.value})}/></label>
        <label>趋势依据 <Select aria-label="趋势依据" value={plan.mode} style={{minWidth:190}} onChange={mode=>change({mode})}
          options={[{value:"image",label:"仅保留历史原图"},{value:"table",label:"按原表数值重建"},{value:"trial",label:"用已确认投诉率试算"}]}/></label>
        <label>关联原图 <Select allowClear aria-label="关联原图" value={plan.image??undefined} style={{minWidth:150}}
          options={review.sources.filter(s=>s.kind==="image").map(s=>({value:s.index,label:s.label}))} onChange={image=>change({image:image??null})}/></label>
        {plan.mode==="table"&&<>
          <label>数据表 <Select aria-label="数据表" value={plan.table??undefined} style={{minWidth:130}}
            options={review.sources.filter(s=>s.kind==="table").map(s=>({value:s.index,label:s.label+" · "+s.columns?.join(" / ")}))} onChange={table=>change({table})}/></label>
          <label>月份轴 <Select aria-label="月份轴" value={plan.month_col} style={{minWidth:110}}
            options={table?.columns?.map((label,value)=>({value,label}))} onChange={month_col=>change({month_col})}/></label>
          <label>系列数值 <Select aria-label="系列数值" value={plan.value_col} style={{minWidth:110}}
            options={table?.columns?.map((label,value)=>({value,label}))} onChange={value_col=>change({value_col})}/></label>
          <label>单位 <Input aria-label="单位" maxLength={30} value={plan.unit||""} onChange={e=>change({unit:e.target.value})}/></label>
        </>}
        <label>趋势标题 <Input aria-label="趋势标题" maxLength={120} value={plan.title||""} onChange={e=>change({title:e.target.value})}/></label>
      </div>}
      {review?.config&&<>
        <h4>{review.config.title||"历史趋势"} · {review.stale?"来源有变，待重核":review.decision==="series"?"已确认序列":review.decision==="image"?"已保留原图":"待确认"}</h4>
        {dirty&&<Alert title="修改未提交；下方仍为上次预览" type="info"/>}
        <Space wrap>
          <Button disabled={busy||dirty||conflict||!image} onClick={()=>choose("image")}>确认保留原图</Button>
          <Button disabled={busy||dirty||conflict||review.stale||!points.length} onClick={()=>choose("series")}>确认可核对序列</Button>
          {review.decision!=="pending"&&<Button disabled={busy||dirty||conflict} onClick={()=>choose("pending")}>撤回决定</Button>}
        </Space>
        <div className="trial-models">
          {image&&<section className="store-preview" aria-label="历史原图">
            <h4>{review.config.original_month} · 历史原图</h4>
            {image.image?<img style={{maxWidth:"100%"}} src={image.image} alt={image.text}/>:<p>{image.note||"原件图形不可安全读取"}</p>}
            <p>{image.position} · 不代表本期趋势</p>
          </section>}
          <section className="store-preview" aria-label="趋势序列">
            {points.length?<><ReactECharts option={chartOption} style={{height:245}}/>
              <div className="reading-table"><table><thead><tr><th>月份</th><th>数值 {review.config.unit}</th><th>来源</th></tr></thead>
              <tbody>{points.map(p=><tr key={p.month}><td>{p.month}</td><td>{p.value??"缺数据"}</td><td>{p.source||"待补"}</td></tr>)}</tbody></table></div></>
              : <p>只有原图，未核实任何数据点。可补充可读表格或确认同口径试算后重建。</p>}
          </section>
        </div>
      </>}
    </Spin>
  </section>;
}
