import { useEffect,useState } from "react";
import { Alert,Button,Checkbox,Input,Select,Space,Spin } from "antd";
import { humanError } from "../api";
import type { components } from "../api-types.gen";

type Draft=components["schemas"]["ReportReview"];
type Review=components["schemas"]["HandoffReview"];
type Created=components["schemas"]["HandoffCreated"];

export default function ReadingHandoff({draft,close,open}:{draft:Draft;close:()=>void;open:(profile:string)=>void}) {
  const [review,setReview]=useState<Review>();
  const [title,setTitle]=useState(draft.name.replace(/\.[^.]+$/,""));
  const [month,setMonth]=useState("");
  const [date,setDate]=useState("");
  const [keep,setKeep]=useState(false);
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
      setReview(next);setConflict(false);
      setMonth(next.periods[0]||"");setDate(next.date_fields.length===1?next.date_fields[0]:"");
    }catch(e){setError(humanError(e));}finally{setBusy(false);}
  }
  useEffect(()=>{void refresh();},[endpoint]);
  async function create() {
    if(!review)return;
    setBusy(true);setError("");
    try{
      const r=await fetch(endpoint,{method:"POST",headers:{"Content-Type":"application/json"},
        body:JSON.stringify({revision:review.revision,title:title.trim(),month,date_field:date,keep_static:keep})});
      if(r.status===409)setConflict(true);
      if(!r.ok)throw new Error(await r.text());
      const result:Created=await r.json();
      open(result.profile);
    }catch(e){setError(humanError(e));}finally{setBusy(false);}
  }
  return <section className="reading-fragments" aria-label="交接到常规方案">
    <Space wrap>
      <Button disabled={busy} onClick={close}>返回原文核对</Button>
      {review?.profile ? <Button type="primary" onClick={()=>open(review.profile!)}>打开已创建的方案</Button> :
        <Button type="primary" loading={busy} disabled={busy||!review?.ready||!month||!date||!title.trim()||conflict||(!!review?.static_positions.length&&!keep)}
          onClick={create}>创建独立方案并打开</Button>}
      {(conflict||(!review&&error))&&<Button onClick={refresh}>读取最新版本</Button>}
    </Space>
    <p>创建独立的本地方案，不会改写原报告或其他方案。正式动态指标只接入已确认的有效订单数、投诉单数和投诉率。</p>
    {error&&<Alert showIcon type="error" title={error}/>}
    <Spin spinning={busy}>
      {review&&<>
        {!review.ready&&!review.profile&&<Alert type="info" showIcon title="尚未完成动态口径"
          description="先配对本报告与同期原始订单，完成试算，并明确确认按订单号去重；其他口径暂不自动生成。"/>}
        <div className="store-settings">
          <label>独立方案标题 <Input aria-label="独立方案标题" value={title} maxLength={120} onChange={e=>setTitle(e.target.value)}/></label>
          <label>首次真实数据期间 <Select aria-label="首次真实数据期间" style={{minWidth:160}} value={month||undefined}
            onChange={setMonth} options={review.periods.map(m=>({value:m,label:m}))}/></label>
          <label>订单日期列 <Select aria-label="订单日期列" style={{minWidth:145}} value={date||undefined}
            onChange={setDate} options={review.date_fields.map(c=>({value:c,label:c}))}/></label>
        </div>
        <p>未确认 {review.pending} 项不会进入方案。门店表、图表和未绑定数字不会自动重算。</p>
        {!!review.static_positions.length&&<Checkbox checked={keep} onChange={e=>setKeep(e.target.checked)}>
          明确保留已确认正文为历史静态参考（{review.static_positions.length} 项，带原文位置）
        </Checkbox>}
      </>}
    </Spin>
  </section>;
}
