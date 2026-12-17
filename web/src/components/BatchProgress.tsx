import { useEffect, useState } from "react";
import { Alert, Button, Input, Select, Space, Tag } from "antd";

const statusText:Record<string,string>={queued:"等待中",running:"生成中",done:"已完成",partial:"部分完成",failed:"失败",revoked:"授权失效",interrupted:"中断"};
const formatText:Record<string,string>={html:"HTML",docx:"Word",xlsx:"Excel",summary:"AI 摘要"};
type Slot={format:string;status:string;reason?:string;attempts:number;
  attemptLog?:{number:number;status:string;reason?:string;finishedAt?:string}[]};
type Row={id:string;role:string;recipient:string;status:string;formats:Slot[]};
type Progress={batch:string;phase:"running"|"settled";counts:Record<string,number>;total:number;selected:number;
  roles:Record<string,{total:number;done:number;problems:number}>;entries:Row[]};
const PER_PAGE=30;

class ProgressHttpError extends Error {
  constructor(readonly status:number,message:string){super(message)}
}

async function api<T>(url:string,init?:RequestInit):Promise<T>{
  const r=await fetch(url,{cache:"no-store",...init});
  const data=await r.json().catch(()=>null);
  if(!r.ok) throw new ProgressHttpError(r.status,typeof data?.detail==="string"?data.detail:"读取批次失败");
  if(!data) throw Error("连接中断，暂时无法读取批次");
  return data as T;
}

export default function BatchProgress({url,onSettled,onUnavailable}:{url:string;onSettled:()=>void;onUnavailable:()=>void}){
  const [report,setReport]=useState<Progress>();
  const [error,setError]=useState("");
  const [filter,setFilter]=useState("");
  const [q,setQ]=useState("");
  const [page,setPage]=useState(0);
  const [serial,setSerial]=useState(0);
  const [retrying,setRetrying]=useState(false);
  const [retryError,setRetryError]=useState("");
  const [loadedTime,setLoadedTime]=useState<Date>();
  useEffect(()=>{
    const abort=new AbortController();
    let timer:ReturnType<typeof setTimeout>;
    const tick=async()=>{
      try{
        const next=await api<Progress>(url+"/progress?"+new URLSearchParams({
          q,status:filter,offset:String(PER_PAGE*page),limit:String(PER_PAGE),
        }),{signal:abort.signal});
        if(abort.signal.aborted)return;
        setError("");setReport(next);setLoadedTime(new Date());
        if(next.phase==="settled")onSettled();
        else timer=setTimeout(tick,750);
      }catch(e){
        if(abort.signal.aborted)return;
        if(e instanceof ProgressHttpError&&[401,403,404].includes(e.status)){
          setReport(undefined);setLoadedTime(undefined);setRetryError("");
          setError("当前批次不可查看，或已无权访问");
          onUnavailable();
          return;
        }
        setError(String((e as Error).message));
        timer=setTimeout(tick,3000);
      }
    };
    timer=setTimeout(tick,120);
    return ()=>{abort.abort();clearTimeout(timer)};
  },[url,q,filter,page,serial,onSettled,onUnavailable]);
  const retry=async(entry?:string,format?:string)=>{
    if(retrying)return;
    setRetrying(true);setRetryError("");
    try{
      await api(url+"/retry",{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify({entry,format})});
      setSerial(n=>n+1);
    }catch(e){
      if(e instanceof ProgressHttpError&&[401,403,404].includes(e.status)){
        setReport(undefined);setLoadedTime(undefined);
        setError("当前批次不可查看，或已无权访问");onUnavailable();
      }else setRetryError(String((e as Error).message))
    }
    finally{setRetrying(false)}
  };
  const problems=(report?.counts.failed??0)+(report?.counts.partial??0)+(report?.counts.revoked??0);
  const failedFormats=report?.entries.some(x=>x.formats.some(s=>s.status==="failed"));
  const mayRetry=!error&&!retrying&&report?.phase==="settled";
  return <section aria-label="本批生成进度" style={{marginBlock:16}}>
    <h4>逐份进度</h4>
    {error&&<Alert type="warning" showIcon title={error}
      description={loadedTime?"暂显示上次读取的进度（"+loadedTime.toLocaleTimeString()+"），恢复后会继续读取原批次，不重新生成":"请重新读取，或返回批次历史重新选择"}/>}
    {error&&<Button onClick={()=>setSerial(n=>n+1)}>恢复读取</Button>}
    {retryError&&<Alert type="warning" title={retryError}/>}
    {!report?(error?null:<p role="status">读取本批任务…</p>):<>
      <p role="status">{report.counts.done} / {report.total} 份完成 · {problems} 份有未交付 · {report.counts.running} 份生成中 · {report.counts.queued} 份等待</p>
      <Space wrap>{Object.entries(report.roles).map(([role,c])=><Tag key={role}>{role}：{c.done}/{c.total} · 未交付 {c.problems}</Tag>)}</Space>
      <div style={{marginBlock:8}}>
        <Space wrap>
          <Input aria-label="搜索交付对象" placeholder="搜索对象或版本" allowClear value={q} onChange={e=>{setPage(0);setQ(e.target.value)}}/>
          <Select aria-label="分项状态" value={filter} onChange={value=>{setPage(0);setFilter(value)}} style={{width:130}}
            options={[{value:"",label:"全部状态"},{value:"problems",label:"有未交付"},...Object.entries(statusText).map(([value,label])=>({value,label}))]}/>
          <Button disabled={!mayRetry||!problems} onClick={()=>void retry()}>仅重试失败项</Button>
        </Space>
      </div>
      <ul aria-label="交付分项" style={{maxHeight:320,overflow:"auto"}}>
        {report.entries.length===0&&<li>没有匹配分项</li>}
        {report.entries.map(row=><li key={row.id}>
          <span>{row.role} · {row.recipient} · {statusText[row.status]??row.status}</span>
          {(row.status==="partial"||row.status==="failed"||row.status==="revoked"||row.formats.some(s=>s.attempts>1))&&<>
            <Button type="link" size="small" disabled={!mayRetry||!row.formats.some(s=>s.status==="failed")} onClick={()=>void retry(row.id)}>重试本份失败格式</Button>
            <details><summary>原因与尝试次数</summary>
              <ul>{row.formats.map(slot=><li key={slot.format}>{formatText[slot.format]??slot.format} · {statusText[slot.status]} · 第 {slot.attempts} 次
                {slot.reason&&" · "+slot.reason}
                {!!slot.attemptLog?.length&&<ol>{slot.attemptLog.map(a=><li key={a.number}>
                  尝试 {a.number} · {statusText[a.status]??a.status}{a.finishedAt?" · "+new Date(a.finishedAt).toLocaleTimeString():""}
                  {a.reason?" · "+a.reason:""}
                </li>)}</ol>}
                {slot.status==="failed"&&<Button type="link" size="small" disabled={!mayRetry||slot.attempts>=20} onClick={()=>void retry(row.id,slot.format)}>
                  重试 {formatText[slot.format]}</Button>}
              </li>)}</ul>
            </details>
          </>}
        </li>)}
      </ul>
      <Space><Button disabled={!page} onClick={()=>setPage(x=>x-1)}>上一页分项</Button>
        <span>第 {page+1} 页 · 共 {report.selected} 份</span>
        <Button disabled={(page+1)*PER_PAGE>=report.selected} onClick={()=>setPage(x=>x+1)}>下一页分项</Button>
      </Space>
      {!failedFormats&&filter==="problems"&&report.selected>0&&<p>仍有未交付项，只有当前获准的生成失败格式可以重试。</p>}
    </>}
  </section>;
}
