import { lazy, Suspense, useCallback, useEffect, useMemo, useRef, useState } from "react";
import { Alert, Button, Checkbox, Input, Modal, Select, Space, Table, Tag } from "antd";
import { ApiError, humanError } from "../api";
import BatchProgress from "./BatchProgress";

const DocxArtifact=lazy(()=>import("./DocxArtifact"));

type Role = { id: string; label: string; kind: string; formats: string[]; summaryEnabled?:boolean; references?:{id:string;label:string}[];
  blocks: {id:string; label:string; kind:string}[] };
type Recipient = { id:string; label:string; kind:string; parent?:string };
type Options = { title:string; period:string; ready:boolean; version?:number; reason?:string; roles:Role[]; recipients:Recipient[] };
type Item = { id:string; role:string; recipient:string; recipientPath:string[]; formats:string[]; coverage:number; rows:number;
  problems:string[]; summaryPreview?:{labels:string[];ready:boolean;note?:string}; comparison?:{company:string;local:string;period:string}; comparisonNote?:string; fileNames?:{name:string;format:string}[]; blocks:{ id:string; label:string; kind:string; headers:string[]; rows:string[][]; rowCount?:number; values:number[] }[] };
type Review = { entries: Item[]; count:number; recipientCount:number; fileCount:number; blockers:number; message?:string; token?:string; version?:number; period?:string;
  summary?:{requested:number;planned:number;limit:number;overLimit:boolean};
  basis?:Record<string,{field:string;op:string;value?:unknown}[]> };
type Filed = {name:string;format:string;recipient:string;role:string;available?:boolean};
type Result = { batch:string; version:number; period:string; phase?:"running"|"settled"; createdAt?:string; limited?:boolean; selection?:Picks; basis?:Review["basis"]; entries:{id:string;status:string;recipient?:string;role?:string;reason?:string}[]; files:Filed[] };
type HistoryRow = {batch:string;period:string;phase?:string;version:number;createdAt:string;count:number;files:number;limited:boolean};
type PackagePlan = { token:string; label:string; count:number; files:string[]; excluded:{id:string;label:string;format?:string;reason:string}[]; tooLarge:boolean };
type Picks = { roles:string[]; scope:string[]; blocks:Record<string,string[]>; tone:Record<string,string>; formats:Record<string,string[]>; names:Record<string,string>; display:Record<string,string>; references?:Record<string,string>; summary_roles?:string[] };

async function query<T>(url: string, method = "GET", body?: unknown): Promise<T> {
  const r=await fetch(url,{method,headers:{"Content-Type":"application/json"},...(body ? {body:JSON.stringify(body)} : {})});
  const j=await r.json();
  if (!r.ok) throw new ApiError(r.status, typeof j.detail==="string" ? j.detail : "请刷新并检查批量配置。");
  return j as T;
}
async function saveFile(url:string,name:string,body?:unknown){
  const r=await fetch(url,body?{method:"POST",cache:"no-store",headers:{"Content-Type":"application/json"},body:JSON.stringify(body)}:{cache:"no-store"});
  if(!r.ok){const j=await r.json();throw new ApiError(r.status,typeof j.detail==="string"?j.detail:"文件读取失败");}
  const href=URL.createObjectURL(await r.blob());
  const a=document.createElement("a");
  a.href=href;a.download=name;a.click();
  setTimeout(()=>URL.revokeObjectURL(href),1000);
}
const formats: Record<string,string> = {html:"HTML",docx:"Word",xlsx:"Excel",summary:"AI 摘要"};
const kinds: Record<string,string> = {headquarters:"总部",region:"区域",store:"门店"};
export default function BatchDelivery({profile,dirty,onClose}: {profile:string;dirty:boolean;onClose:()=>void}) {
  const path="/api/batch-reports/"+encodeURIComponent(profile);
  const [options,setOptions]=useState<Options>();
  const [error,setError]=useState("");
  const [choices,setChoices]=useState<Picks>({roles:[],scope:[],blocks:{},tone:{},formats:{},names:{},display:{},references:{},summary_roles:[]});
  const [review,setReview]=useState<{key:string;data:Review}>();
  const [result,setResult]=useState<Result>();
  const [at,setAt]=useState("");
  const [working,setWorking]=useState(false);
  const [submitting,setSubmitting]=useState(false);
  const [showConfirm,setShowConfirm]=useState(false);
  const [previewFormat,setPreviewFormat]=useState("");
  const [previewHtml,setPreviewHtml]=useState("");
  const [previewError,setPreviewError]=useState("");
  const [attempt,setAttempt]=useState(0);
  const [metadataAttempt,setMetadataAttempt]=useState(0);
  const [file,setFile]=useState<Filed>();
  const [fileHtml,setFileHtml]=useState("");
  const [collectError,setCollectError]=useState("");
  const [collecting,setCollecting]=useState(false);
  const [packing,setPacking]=useState(false);
  const [packOrg,setPackOrg]=useState("");
  const [packAttempt,setPackAttempt]=useState(0);
  const [packagePlan,setPackagePlan]=useState<PackagePlan>();
  const [packError,setPackError]=useState("");
  const [history,setHistory]=useState<{items:HistoryRow[];more:boolean}>();
  const [historyOpen,setHistoryOpen]=useState(false);
  const [past,setPast]=useState<Result>();
  const [historyError,setHistoryError]=useState("");
  const [historySearch,setHistorySearch]=useState("");
  const [historyOrg,setHistoryOrg]=useState("");
  const [historyPage,setHistoryPage]=useState(0);
  const [pickedBatch,setPickedBatch]=useState("");
  const [historyAttempt,setHistoryAttempt]=useState(0);
  const shown=past??result;
  const batchPath=shown ? path+"/"+shown.batch : "";
  const resultEpoch=useRef(0);
  const clearUnavailable=useCallback(()=>{
    if(!shown?.batch)return;
    const id=shown.batch;
    resultEpoch.current++;
    const clear=(v?:Result)=>v?.batch===id
      ? {...v,entries:[],files:[],basis:undefined,selection:undefined,phase:"running" as const}:v;
    (past?setPast:setResult)(clear);
    setFile(undefined);setPacking(false);setPackagePlan(undefined);
  },[shown?.batch,!!past]);
  const refreshResult=useCallback(()=>{
    if(!shown?.batch)return;
    const id=shown.batch,history=!!past,epoch=resultEpoch.current;
    query<Result>(path+"/history/"+id).then(item=>{
      if(epoch!==resultEpoch.current)return;
      const update=(v?:Result)=>v?.batch===id?item:v;
      (history?setPast:setResult)(update);
    }).catch(()=>{ /* last verified progress stays visible */ });
  },[path,shown?.batch,!!past]);
  useEffect(()=>{
    if(!historyOpen)return;
    setHistory(undefined);setHistoryError("");
    let live=true;
    const params=new URLSearchParams({period:historySearch,organization:historyOrg,offset:String(historyPage*20)});
    const timer=setTimeout(()=>query<{items:HistoryRow[];more:boolean}>(path+"/history?"+params)
      .then(d=>live&&setHistory(d)).catch(e=>live&&setHistoryError(humanError(e))),175);
    return ()=>{live=false;clearTimeout(timer)};
  },[path,historyOpen,historySearch,historyOrg,historyPage,historyAttempt]);
  useEffect(()=>{
    if(!pickedBatch)return;
    setHistoryError("");
    let live=true;
    query<Result>(path+"/history/"+pickedBatch).then(d=>{if(live){setPast(d);setHistoryOpen(false);setPickedBatch("");}})
      .catch(e=>{if(live){setHistoryError(humanError(e));setPickedBatch("");}});
    return ()=>{live=false};
  },[path,pickedBatch]);
  const newBatch=(from?:Picks)=>{
    if(from&&options){
      const allowed=new Set(options.recipients.map(r=>r.id)),roles=new Set(options.roles.map(r=>r.id));
      setChoices({...from,scope:from.scope.filter(x=>allowed.has(x)),roles:from.roles.filter(x=>roles.has(x)),summary_roles:[]});
    }else setChoices(v=>({...v,summary_roles:[]}));
    setPast(undefined);setResult(undefined);setReview(undefined);setError("");setAttempt(x=>x+1);
  };
  const actualUrl=batchPath&&file?batchPath+"/files/"+encodeURIComponent(file.name):"";
  useEffect(()=>{
    setCollectError("");setFileHtml("");
    if(!actualUrl||file?.format==="docx")return;
    const abort=new AbortController();
    fetch(actualUrl+"?view=true",{cache:"no-store",signal:abort.signal}).then(async r=>{
      if(!r.ok)throw new ApiError(r.status,(await r.json()).detail??"成品读取失败");
      return r.text();
    }).then(v=>!abort.signal.aborted&&setFileHtml(v)).catch(e=>!abort.signal.aborted&&setCollectError(humanError(e)));
    return ()=>abort.abort();
  },[actualUrl,file?.format]);
  useEffect(()=>{
    setPackagePlan(undefined);setPackError("");
    if(!packing||!batchPath)return;
    let live=true;
    query<PackagePlan>(batchPath+"/package"+(packOrg?"?organization="+encodeURIComponent(packOrg):""))
      .then(d=>live&&setPackagePlan(d)).catch(e=>live&&setPackError(humanError(e)));
    return ()=>{live=false};
  },[batchPath,packing,packOrg,packAttempt]);
  const downloadPackage=async()=>{
    if(!packagePlan||!shown||collecting)return;
    setCollecting(true);setPackError("");
    try {await saveFile(batchPath+"/package",shown.period+"-"+packagePlan.label+"-"+shown.batch.slice(0,8)+".zip",
      {token:packagePlan.token,organization:packOrg||null});}
    catch(e){setPackError(humanError(e));setPackagePlan(undefined);}
    finally{setCollecting(false);}
  };
  useEffect(()=>{
    let live=true;
    setError("");
    query<Options>(path).then(value=>{if(!live)return;
      setOptions(value);
      const roots=value.recipients.filter(r=>r.kind==="headquarters");
      setChoices({roles:value.roles.map(r=>r.id),scope:(roots.length?roots:value.recipients).map(r=>r.id),blocks:{},tone:{},formats:{},names:{},display:{},references:{},summary_roles:[]});
    }).catch(e=>live&&setError(humanError(e)));
    return ()=>{live=false};
  },[path,metadataAttempt]);
  const key=useMemo(()=>JSON.stringify(choices),[choices]);
  useEffect(()=>{
    if(!options?.ready||dirty||result)return;
    let live=true;
    setWorking(true);setError("");
    const job=setTimeout(()=>query<Review>(path+"/review","POST",JSON.parse(key)).then(d=>{
      if(live){setReview({key,data:d});setAt(d.entries[0]?.id??"");}
    }).catch(e=>live&&setError(humanError(e))).finally(()=>live&&setWorking(false)),200);
    return ()=>{live=false;clearTimeout(job)};
  },[options?.ready,dirty,path,key,result,attempt]);
  const current=review?.key===key ? review.data : undefined;
  const item=current?.entries.find(e=>e.id===at);
  const previewUrl=current?.token && item && previewFormat
    ? path+"/preview/"+current.token+"/"+encodeURIComponent(item.id)+"/"+previewFormat : "";
  useEffect(()=>{
    setPreviewError("");setPreviewHtml("");
    if(!previewUrl || previewFormat==="docx")return;
    const abort=new AbortController();
    fetch(previewUrl,{signal:abort.signal}).then(async r=>{
      if(!r.ok)throw new ApiError(r.status, (await r.json()).detail??"预览读取失败");
      return r.text();
    }).then(text=>!abort.signal.aborted&&setPreviewHtml(text))
      .catch(e=>!abort.signal.aborted&&setPreviewError(humanError(e)));
    return ()=>abort.abort();
  },[previewUrl,previewFormat]);
  const confirm=async ()=>{
    if(!current?.token||current.blockers||working||dirty||submitting||result)return;
    setSubmitting(true);setError("");
    setShowConfirm(false);
    try {
      const job=await query<Pick<Result,"batch"|"period"|"version"|"phase">>(path+"/confirm","POST",{token:current.token,background:true});
      setResult({...job,entries:[],files:[]});
    }
    catch(e){setError(humanError(e));setReview(undefined);}
    finally {setSubmitting(false);}
  };
  return <Modal title="批量报告工作区" width={1040} open onCancel={submitting?undefined:onClose} closable={!submitting}
    footer={[
      <Button key="back" onClick={onClose} disabled={submitting}>返回当前报告</Button>,
      <Button key="apply" type="primary" disabled={!current?.token||!!current?.blockers||working||dirty||!!shown}
        loading={submitting} onClick={()=>setShowConfirm(true)}>确认生成 {current?.count??0} 份</Button>,
    ]}>
    <h3>{options?.title??profile}</h3>
    <p>{options?.period??"读取期间…"} · {options?.ready ? "本地数据 v"+options.version+" 已就绪":"待就绪"}</p>
    {dirty&&<Alert type="warning" showIcon title="当前有未保存的编辑" description="批量报告只使用已保存方案。先返回当前报告保存，草稿不会被清空。"/>}
    {options?.reason&&<Alert type="info" title={options.reason} showIcon/>}
    <Space wrap>
      <Button onClick={()=>{setPickedBatch("");setHistoryOpen(true)}} disabled={submitting}>批次历史</Button>
      {shown&&options?.ready&&<Button onClick={()=>newBatch(past?.selection)}>新建批次</Button>}
      {past&&<Button onClick={()=>setPast(undefined)}>返回当前清单</Button>}
    </Space>
    <Modal title="批次历史" open={historyOpen} onCancel={()=>{setHistoryOpen(false);setPickedBatch("")}}
      footer={<Space>
        <Button disabled={!historyPage} onClick={()=>setHistoryPage(x=>x-1)}>上一页</Button>
        <Button disabled={!history?.more} onClick={()=>setHistoryPage(x=>x+1)}>下一页</Button>
        <Button onClick={()=>{setHistoryOpen(false);setPickedBatch("")}}>返回当前清单</Button>
      </Space>}>
      <Space wrap>
        <Input aria-label="按期间筛选" placeholder="按期间筛选" value={historySearch} allowClear
          onChange={e=>{setHistoryPage(0);setHistorySearch(e.target.value)}}/>
        <Select aria-label="按组织筛选历史" value={historyOrg} onChange={v=>{setHistoryPage(0);setHistoryOrg(v)}} style={{minWidth:160}}
          options={[{value:"",label:"所有获准组织"},...(options?.recipients??[]).map(r=>({value:r.id,label:r.label}))]}/>
      </Space>
      {historyError?<><Alert type="warning" title={historyError}/><Button onClick={()=>setHistoryAttempt(x=>x+1)}>刷新历史</Button></>
        :history ? <ul aria-label="历史批次列表">{!history.items.length&&<li>没有匹配且仍可访问的批次</li>}
            {history.items.map(row=><li key={row.batch}><Button type="link" loading={pickedBatch===row.batch} onClick={()=>setPickedBatch(row.batch)}>
              {row.period} · 数据 v{row.version} · {row.batch.slice(0,8)}{row.phase==="running"?" · 进行中":""}
            </Button><span>{new Date(row.createdAt).toLocaleString()} · {row.count} 份 · {row.files} 个可取文件{row.limited?" · 按当前权限筛选":""}</span></li>)}</ul>
          :<p>读取本地批次记录…</p>}
    </Modal>
    {error&&<Alert type="error" title={error} showIcon/>}
      {(!options?.ready || error)&&<Button onClick={()=>{setOptions(undefined);setMetadataAttempt(x=>x+1)}} disabled={submitting}>重新检查</Button>}
    {options?.ready&&!shown&&<Button type="link" disabled={working||submitting||dirty}
      onClick={()=>{setReview(undefined);setAttempt(x=>x+1)}}>重新核对范围</Button>}
    {options?.ready&&!shown&&<div style={{display:"grid",gridTemplateColumns:"minmax(280px, 1.2fr) minmax(250px, 1fr)",gap:24}}>
      <section aria-label="生成清单">
        <h4>生成清单</h4>
        <p role="status">{working?"核对范围和真实数据…":current ?
          `${current.count} 份 · ${current.recipientCount} 个接收对象 · ${current.fileCount} 个文件${current.summary?.requested ? "（普通） · "+current.summary.planned+" 份可选 AI 摘要" : ""}` : "请核对组织和版本"}</p>
        {current?.message&&<Alert type="info" title={current.message}/>}
        {current?.summary?.overLimit&&<Alert type="warning" showIcon
          title={`已选 ${current.summary.requested} 份 AI 摘要，每批最多 ${current.summary.limit} 份`}
          description="没有自动删减任何接收对象或摘要。可取消部分角色的摘要，或关闭本批摘要后继续，普通文件范围不变。"
          action={<Button onClick={()=>setChoices(v=>({...v,summary_roles:[]}))}>仅生成普通文件</Button>}/>}
        <ul style={{maxHeight:240,overflow:"auto",paddingInlineStart:16}}>
          {current?.entries.map(e=><li key={e.id}>
            <Button type="link" onClick={()=>setAt(e.id)}>{e.role} · {e.recipient}</Button>
            <span>{e.coverage} 家门店 · {e.formats.map(f=>formats[f]).join(" / ")}</span>
            {!!e.fileNames?.length&&<details><summary>拟定文件名</summary><ul>
              {e.fileNames.map(f=><li key={f.name}>{f.name}</li>)}
            </ul></details>}
            {e.problems.map(p=><p key={p} role="alert">{p}</p>)}
          </li>)}
        </ul>
        {item&&<section aria-label="所选预览">
          <h4>{item.role} · {item.recipient}</h4>
          <p>{item.recipientPath.join(" / ")} · {item.rows} 条获准记录</p>
          <Button size="small" disabled={!current?.token} onClick={()=>setPreviewFormat(item.formats[0]??"")}>查看版式预览</Button>
          {item.summaryPreview&&<Alert title="已选择隔离摘要" type="info" showIcon
            description={item.summaryPreview.ready?("确认后只发送本对象获准汇总："+item.summaryPreview.labels.join("、"))
              :(item.summaryPreview.note??"模型服务不可用")+"；正文仍能生成，摘要状态单独显示。"}/>}
          {item.comparison&&<Alert title="授权对标" type="info" showIcon
            description={`本区 ${item.comparison.local} · 总部参考值 ${item.comparison.company} · ${item.comparison.period} · 同期同口径百分比均值，仅发布汇总`}/>}
          {item.comparisonNote&&<Alert title="不使用对标" description={item.comparisonNote} type="info" showIcon/>}
          {item.blocks.map((b,i)=><div key={b.id}><h5>{i+1}. {b.label}</h5>
            {b.kind==="chart"&&<Space direction="vertical" style={{width:"100%"}}>{b.values.slice(0,12).map((v,j)=>
              <div key={j}><span>{b.rows[j]?.[0]}</span><div aria-hidden="true"
                style={{background:"var(--primary)",height:6,width:100*Math.abs(v??0)/(Math.max(1,...b.values.map(x=>Math.abs(x??0))))+"%"}}/></div>)}</Space>}
            <Table rowKey={(_,idx)=>String(idx)} size="small" pagination={false} scroll={{x:true}}
              dataSource={b.rows.slice(0,8)} columns={b.headers.map((header,j)=>({title:header,key:j,render:(_:unknown,row:string[])=>row[j]}))}/>
            {(b.rowCount??b.rows.length)>8&&<p>预览前 8 行；实际文件包含已核对的 {b.rowCount??b.rows.length} 行完整结果。</p>}
          </div>)}
        </section>}
      </section>
      <section aria-label="选择接收对象和版本">
        <h4>接收对象</h4>
        <Select mode="multiple" showSearch optionFilterProp="label" aria-label="接收对象范围" disabled={dirty||submitting}
          value={choices.scope} onChange={scope=>setChoices(v=>({...v,scope}))} style={{width:"100%"}}
          options={options.recipients.map(r=>({value:r.id,label:r.kind==="headquarters"?"全部获准对象":`${r.label} · ${r.parent} · ${kinds[r.kind]}`}))}/>
        <h4>角色版本</h4>
        {options.roles.map(r=>{
          const enabled=choices.roles.includes(r.id);
          return <section key={r.id} style={{marginBlock:12}} aria-label={r.label+"设置"}>
            <Checkbox disabled={dirty||submitting} checked={enabled} onChange={e=>setChoices(v=>({
              ...v,roles:e.target.checked?[...v.roles,r.id]:v.roles.filter(x=>x!==r.id),
              blocks:Object.fromEntries(Object.entries(v.blocks).filter(([k])=>k!==r.id)),
              tone:Object.fromEntries(Object.entries(v.tone).filter(([k])=>k!==r.id)),
              formats:Object.fromEntries(Object.entries(v.formats).filter(([k])=>k!==r.id)),
              names:Object.fromEntries(Object.entries(v.names).filter(([k])=>k!==r.id)),
              display:Object.fromEntries(Object.entries(v.display).filter(([k])=>k!==r.id)),
              references:Object.fromEntries(Object.entries(v.references??{}).filter(([k])=>k!==r.id)),
              summary_roles:v.summary_roles?.filter(x=>x!==r.id)??[],
            }))}>{r.label}</Checkbox><Tag>{r.formats.map(f=>formats[f]).join(" / ")}</Tag>
            {enabled&&<details><summary>内容与文风</summary>
              <Checkbox.Group disabled={dirty||submitting} options={r.blocks.map(b=>({value:b.id,label:b.label}))}
                value={choices.blocks[r.id]??r.blocks.map(b=>b.id)}
                onChange={blocks=>setChoices(v=>({...v,blocks:{...v.blocks,[r.id]:blocks}}))}/>
              <Select aria-label={r.label+"文风"} value={choices.tone[r.id]} placeholder="当前角色默认文风"
                size="small" disabled={dirty||submitting} options={[{value:"brief",label:"简报"},{value:"explain",label:"带说明"}]}
                onChange={value=>setChoices(v=>({...v,tone:{...v.tone,[r.id]:value}}))}/>
            </details>}
            {enabled&&r.summaryEnabled&&<div style={{marginBlock:8}}>
              <Checkbox aria-label={r.label+"隔离摘要"} disabled={dirty||submitting}
                checked={choices.summary_roles?.includes(r.id)??false}
                onChange={e=>{const checked=e.target.checked;setChoices(v=>({...v,
                  summary_roles:checked?[...(v.summary_roles??[]),r.id]:v.summary_roles?.filter(x=>x!==r.id)??[],
                }))}}>另生成一份 AI 摘要</Checkbox>
            </div>}
            {enabled&&r.kind==="region"&&!!r.references?.length&&<div style={{marginBlock:8}}>
              <span>总部对标：</span>
              <Select aria-label={r.label+"授权对标"} style={{minWidth:210}} disabled={dirty||submitting}
                value={choices.references?.[r.id]??""}
                options={[{value:"",label:"关闭对标"},...r.references.map(x=>({value:x.id,label:x.label}))]}
                onChange={value=>setChoices(v=>{
                  const next={...v.references};if(value)next[r.id]=value;else delete next[r.id];
                  return {...v,references:next};
                })}/>
            </div>}
            {enabled&&<details><summary>输出与命名</summary>
              <Select mode="multiple" aria-label={r.label+"文件格式"} style={{width:"100%"}} disabled={dirty||submitting}
                value={choices.formats[r.id]??r.formats} options={r.formats.map(f=>({value:f,label:formats[f]}))}
                onChange={value=>setChoices(v=>({...v,formats:{...v.formats,[r.id]:value}}))}/>
              <Input aria-label={r.label+"显示名"} value={choices.display[r.id]??r.label} disabled={dirty||submitting}
                onChange={e=>{const value=e.target.value;setChoices(v=>({...v,display:{...v.display,[r.id]:value}}))}}/>
              <Input aria-label={r.label+"命名规则"} value={choices.names[r.id]??"{period}-{role}-{recipient}-{recipientId}"}
                disabled={dirty||submitting} onChange={e=>{const value=e.target.value;setChoices(v=>({...v,names:{...v.names,[r.id]:value}}))}}/>
              <p>可用：期间、版本、接收对象及稳定标识；扩展名由格式自动决定。</p>
            </details>}
          </section>;
        })}
        <p>只生成本地文件，不发送。每份文件按其获准范围重新核算。</p>
      </section>
    </div>}
    <Modal title="格式预览 · 尚未生成正式文件" open={!!previewFormat} width={920}
      onCancel={()=>setPreviewFormat("")} destroyOnHidden footer={<Button onClick={()=>setPreviewFormat("")}>返回清单</Button>}>
      {previewUrl ? <>
        <p>{current?.period} · {item?.recipientPath.join(" / ")} · {item?.coverage} 家门店 · 每块预览前 40 行</p>
        <Select aria-label="预览格式" value={previewFormat}
          options={item?.formats.map(f=>({value:f,label:formats[f]}))}
          onChange={value=>setPreviewFormat(value)} style={{minWidth:150}}/>
        {previewError?<Alert type="warning" title={previewError} description="返回清单点「重新核对范围」，不会继续展示上一次的内容。"/>
          :previewFormat==="docx"?<Suspense fallback={<p>读取 Word 预览…</p>}><DocxArtifact key={previewUrl} sourceUrl={previewUrl}/></Suspense>
          :previewHtml?<iframe key={previewUrl} title={formats[previewFormat]+" 预览"} sandbox="" srcDoc={previewHtml}
            style={{width:"100%",height:"52vh",border:"1px solid var(--border)",marginTop:10}}/>:<p>读取当前格式…</p>}
      </>:<Alert type="warning" title="所选清单已变化，返回后请重新核对。"/>}
    </Modal>
    <Modal title="确认本批范围" open={showConfirm} onCancel={()=>setShowConfirm(false)}
      okText="锁定范围并生成" cancelText="返回清单" destroyOnHidden
      onOk={()=>void confirm()} okButtonProps={{disabled:!current?.token || !!current?.blockers || working}}>
      <p>{current?.period} · 数据版本 v{current?.version}</p>
      <p>{current?.count} 份报告 · {current?.recipientCount} 个接收对象 · {current?.fileCount} 个普通文件 · {current?.summary?.planned??0} 份可选 AI 摘要</p>
      {!!current?.summary?.planned&&<Alert type="warning" showIcon title="隔离摘要会调用设置中的模型服务"
        description="模型只收到各对象获准的标量依据，不接收明细、附件或其他对象内容。摘要作为独立附件生成；失败不影响正文。"/>}
      <p>不会发送文件给接收人。数据、定义或权限变化时必须重新核对。</p>
      <details><summary>核对每份范围与规则</summary>
        <ul>{current?.entries.map(e=><li key={e.id}>{e.role} · {e.recipientPath.join(" / ")} · {e.coverage} 家门店</li>)}</ul>
        {Object.entries(current?.basis??{}).map(([mid,terms])=><p key={mid}>{mid}：{terms.map(t=>
          `${t.field} ${t.op}${t.value===undefined?"":" "+JSON.stringify(t.value)}`).join("；")}</p>)}
      </details>
    </Modal>
    {shown?.phase&&<BatchProgress key={shown.batch} url={batchPath} onSettled={refreshResult} onUnavailable={clearUnavailable}/>}
    {shown&&shown.phase!=="running"&&<section aria-label="完成的批量文件">
      <Alert type={shown.entries.some(e=>e.status!=="done")?"warning":"success"}
        title={`已生成 ${shown.files.length} 个文件，未发送`} showIcon/>
      <p>{shown.period} · 已锁定数据版本 v{shown.version}</p>
      {past&&<><p>历史批次 {past.batch.slice(0,8)} · {past.createdAt&&new Date(past.createdAt).toLocaleString()} · 只读</p>
        {past.limited&&<Alert type="info" title="仅显示当前仍有权访问的条目；完整旧规则或选择不可用"/>}</>}
      {Object.keys(shown.basis??{}).length>0&&<details><summary>查看本批使用的规则</summary>
        {Object.entries(shown.basis??{}).map(([mid,terms])=><p key={mid}>{mid}：{terms.map(t=>
          `${t.field} ${t.op}${t.value===undefined?"":" "+JSON.stringify(t.value)}`).join("；")}</p>)}</details>}
      {shown.entries.filter(x=>x.status!=="done").map(e=><p key={e.id} role="alert">{e.role ? e.role+" · " : ""}{e.recipient??e.id} · {e.reason}</p>)}
      <Button onClick={()=>{setPackOrg("");setPacking(true)}}>打包已完成</Button>
      <ul>{shown.files.map(f=><li key={f.name}>
        {f.available===false?<span>{f.role} · {f.recipient} · {formats[f.format]} · 原件缺失</span>
        :<a download href={path+"/"+shown.batch+"/files/"+encodeURIComponent(f.name)}>{f.role} · {f.recipient} · {formats[f.format]}</a>}
        <Button type="link" aria-label={`查看成品：${f.role} · ${f.recipient} · ${formats[f.format]}`}
          onClick={()=>{setFileHtml("");setCollectError("");setFile(f)}}>查看成品</Button>
      </li>)}</ul>
    </section>}
    <Modal title="本批正式成品" width={920} open={!!file} onCancel={()=>setFile(undefined)} destroyOnHidden
      footer={<Space><Button onClick={()=>setFile(undefined)}>返回本批结果</Button>
        <Button type="primary" disabled={!actualUrl} loading={collecting} onClick={async()=>{
          if(!file||!actualUrl||collecting)return;setCollecting(true);setCollectError("");
          try{await saveFile(actualUrl,file.name)}catch(e){setFileHtml("");setCollectError(humanError(e))}
          finally{setCollecting(false)}
        }}>下载本份文件</Button></Space>}>
      {file&&<><p>{shown?.period} · 数据 v{shown?.version} · {file.role} · {file.recipient} · {formats[file.format]}</p>
        <p>{file.name} · 批次 {shown?.batch.slice(0,8)}</p>
        {collectError?<Alert type="warning" title={collectError} showIcon/>
          :file.format==="docx"?<Suspense fallback={<p>读取真实 Word…</p>}><DocxArtifact key={actualUrl} sourceUrl={actualUrl+"?view=true"}/></Suspense>
          :fileHtml?<iframe key={actualUrl} title={formats[file.format]+" 成品"} sandbox="" srcDoc={fileHtml}
            style={{width:"100%",height:"52vh",border:"1px solid var(--border)"}}/>:<p>读取正式文件…</p>}
      </>}
    </Modal>
    <Modal title="按组织打包本批正式成品" open={packing} destroyOnHidden onCancel={()=>setPacking(false)}
      footer={<Space><Button onClick={()=>setPacking(false)}>返回本批结果</Button>
        <Button type="primary" loading={collecting} disabled={!packagePlan?.files.length || packagePlan.tooLarge}
          onClick={()=>void downloadPackage()}>下载 ZIP（不发送）</Button></Space>}>
      <Select aria-label="打包组织" value={packOrg} onChange={v=>{setPackagePlan(undefined);setPackOrg(v)}}
        style={{minWidth:230}} options={[{value:"",label:"所有获准组织"},...(options?.recipients??[]).filter(r=>r.kind!=="headquarters")
          .map(r=>({value:r.id,label:r.label+(r.kind==="store"?" · "+(r.parent??""):"")}))]}/>
      {packError?<><Alert type="warning" title={packError} showIcon/><Button onClick={()=>setPackAttempt(v=>v+1)}>重新核对打包范围</Button></>
        :packagePlan?<><p>{packagePlan.label} · {packagePlan.count} 份 · {packagePlan.files.length} 个实际文件</p>
          {packagePlan.tooLarge&&<Alert type="warning" title="超过单包 64 MiB，请缩小组织范围"/>}
          {!packagePlan.files.length&&<Alert type="info" title="没有仍可领取的正式文件"/>}
          <ul aria-label="本次打包的文件">{packagePlan.files.map(name=><li key={name}>{name}</li>)}</ul>
          {!!packagePlan.excluded.length&&<><h4>未纳入</h4><ul>{packagePlan.excluded.map((e,i)=>
            <li key={e.id+"-"+i}>{e.label} · {e.format?formats[e.format]+" · ":""}{e.reason}</li>)}</ul></>}
        </>:<p>按当前授权核对实际文件…</p>}
      <p>只收集当前获准的正式文件。不补算、不重新生成、不发送。</p>
    </Modal>
  </Modal>;
}
