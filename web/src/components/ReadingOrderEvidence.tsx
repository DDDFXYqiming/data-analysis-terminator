import {createContext, useContext, useEffect, useRef, useState, type MouseEvent, type ReactNode} from "react";
import {orderBindingLabel, orderNumberAmount, type OrderBindingField, type OrderNumberSpan, type StoredOrderNumberBinding} from "../archiveOrderBinding";
import {Alert, Button, Descriptions, Drawer, Input, Pagination, Select, Space, Spin, Table} from "antd";
import "./ReadingOrderEvidence.css";

export type OrderAnchor = {
  label?: string; month?: string; storeLabel?: string; store?: string;
  expected?: {field: OrderBindingField; value: number; datasetVersion?: number; valid?: number; complaints?: number};
  choose?: {span:OrderNumberSpan;field:OrderBindingField;onPick:(binding:StoredOrderNumberBinding)=>void};
};
export type EvidenceFocus = {draft:string; basis:string; month:string; store:string; label:string};
export type EvidenceSession = {draft:string; profile:string; datasetVersion:number; archive?:{job:string;basis:string}; evidenceEndpoint?:string};
export const OrderEvidence = createContext<((target:OrderAnchor, source:HTMLElement)=>void)|null>(null);
type Choice={month:string;store:string;label:string};
type Point=Choice & {source:"current"|"archive";version:string;retained_at:string;total:number|null;cancelled:number|null;
  valid:number;complaints:number;duplicate_rows:number|null;source_rows:number|null;excluded_rows:number|null};
export type OrderEvidenceView={basis:string;profile:string;current_month:string;dataset_version:number;choices:Choice[];point:Point|null;rate:string;
  status:"ready"|"no_valid_orders"|"no_retained_evidence";details:"available"|"not_authorized"|"historical_unavailable"|"temporarily_unavailable"|"expired"|"unverifiable"};
const scopes=[
  {value:"complaints",label:"投诉订单"}, {value:"valid",label:"有效订单"},
  {value:"cancelled",label:"取消订单"}, {value:"all",label:"全部订单"},
];
type View=OrderEvidenceView;
type DetailRow={order:string;day:string;store:string;cancelled:boolean;complaint:boolean};
type DetailView={basis:string;page:number;total:number;rows:DetailRow[]};
const number=(value:number)=>value.toLocaleString("en-US");
const endpoint=(draft:string,suffix="")=>"/api/report-reviews/"+encodeURIComponent(draft)+"/order-evidence"+suffix;
const append=(url:string, values:Record<string,string>)=>url+(url.includes("?")?"&":"?")+new URLSearchParams(values);
class RequestError extends Error {constructor(public status:number,message:string){super(message);}}
async function evidenceFetch<T>(url:string, signal:AbortSignal, body?:unknown):Promise<T>{
  const response=await fetch(url,{
    signal, cache:"no-store",
    ...(body===undefined?{}:{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify(body)}),
  });
  if(!response.ok){
    const error=await response.json().catch(()=>null);
    throw new RequestError(response.status, typeof error?.detail==="string"?error.detail:"暂时读取不到依据，请重试");
  }
  return await response.json() as T;
}

export function archivedOrderMessage(state:View["details"]) {
  switch(state) {
    case "expired": return "这份成品的原订单留存已过期，原汇总仍可查看";
    case "unverifiable": return "无法证明明细属于这份成品，保留原汇总、不提供订单";
    case "temporarily_unavailable": return "历史明细暂时无法读取，原汇总仍可查看";
    case "not_authorized": return "当前未获准查看此版原订单，原成品不变";
    default: return "这份成品未留存可核对的同版原订单，不使用当前数据替代";
  }
}

export async function orderEvidenceToken(focus:EvidenceFocus,conversation:string,signal:AbortSignal){
  const {basis,month,store}=focus;
  const result=await evidenceFetch<{token:string}>(endpoint(focus.draft,"/chat-reference"),signal,
    {basis,month,store,conversation});
  return result.token;
}

export function OrderEvidenceLink({target,children}: {target:OrderAnchor;children:ReactNode}){
  const open=useContext(OrderEvidence);
  return open ? <button type="button" className="order-evidence-link" title="核对这个数字"
    aria-label={[target.label,typeof children==="string"?children:"","查看数字依据"].filter(Boolean).join(" ")}
    onClick={(e:MouseEvent<HTMLButtonElement>)=>{e.stopPropagation();open(target,e.currentTarget);}}>{children}</button> : <>{children}</>;
}

function OrderDetails({detailsURL,job,view,point,back}:{detailsURL:string;job?:string;view:View;point:Point;back:()=>void}){
  const [scope,setScope]=useState("complaints");
  const [filter,setFilter]=useState("");
  const [search,setSearch]=useState("");
  const [page,setPage]=useState(1);
  const [result,setResult]=useState<DetailView>();
  const [error,setError]=useState("");
  const [retry,setRetry]=useState(0);
  const [locked,setLocked]=useState(false);
  useEffect(()=>{
    if(locked)return;
    const controller=new AbortController();
    let checking=false;
    const key={basis:view.basis,month:point.month,store:point.store,...(job?{job}:{})};
    function fail(value:unknown, duringRecheck=false){
      if(controller.signal.aborted)return;
      setResult(undefined);
      if(duringRecheck || value instanceof RequestError && [403,409,410].includes(value.status)){
        setLocked(true);
        controller.abort();
        setFilter("");setSearch("");setPage(1);
      }
      setError(value instanceof Error?value.message:"订单明细暂时无法读取");
    }
    setResult(undefined);
    setError("");
    function preload(){
      void evidenceFetch<DetailView>(detailsURL,controller.signal,{...key,scope,page,search})
        .then(value=>{if(!controller.signal.aborted && !document.hidden && value.basis===view.basis)setResult(value);})
        .catch(fail);
    }
    preload();
    const revalidate=()=>{
      if(document.hidden || checking || controller.signal.aborted)return;
      checking=true;
      void evidenceFetch(detailsURL,controller.signal,{...key,verify_only:true})
        .catch(value=>fail(value,true)).finally(()=>{checking=false;});
    };
    const interval=window.setInterval(revalidate,1500);
    const visibility=()=>{
      if(document.hidden){controller.abort();setResult(undefined);return;}
      setRetry(n=>n+1);
    };
    document.addEventListener("visibilitychange",visibility);
    window.addEventListener("focus",revalidate);
    return ()=>{controller.abort();window.clearInterval(interval);document.removeEventListener("visibilitychange",visibility);
      window.removeEventListener("focus",revalidate);};
  },[detailsURL,job,view.basis,point.month,point.store,scope,page,search,retry,locked]);
  const reset=()=>{setFilter("");setSearch("");setPage(1);setResult(undefined);};
  return <section aria-label="订单明细" className="reading-evidence-detail">
    <Button onClick={back}>返回数字依据</Button>
    <h3>{point.month} · {point.label} · 订单明细</h3>
    {error&&<Alert type="warning" showIcon message={error} action={!locked?<Button onClick={()=>setRetry(n=>n+1)}>重试</Button>:undefined}/>}
    {!locked&&<>
      <Space wrap>
        <Select aria-label="订单范围" value={scope} options={scopes}
          onChange={next=>{setResult(undefined);setScope(next);setPage(1);}}/>
        <Input.Search aria-label="搜索订单号或门店" placeholder="订单号或门店" maxLength={80} value={filter}
          onChange={e=>setFilter(e.target.value)} onSearch={value=>{setResult(undefined);setPage(1);setSearch(value);setRetry(n=>n+1);}}/>
        {(filter||search)&&<Button onClick={()=>{reset();setRetry(n=>n+1);}}>清除搜索</Button>}
      </Space>
      {result ? <>
        <p role="status">共 {number(result.total)} 笔 · 第 {result.page} 页</p>
        <Table<DetailRow> rowKey="order" size="small" pagination={false} dataSource={result.rows}
          locale={{emptyText:search?"找不到匹配的订单":"当前范围无订单"}}
          columns={[
            {title:"订单号",dataIndex:"order"},{title:"下单日期",dataIndex:"day"},{title:"门店",dataIndex:"store"},
            {title:"口径",render:(_,order)=>order.cancelled?"已取消，不计入有效订单":order.complaint?"有效 · 投诉":"有效 · 未投诉"},
          ]}/>
        {result.total>20&&<Pagination size="small" current={page} total={result.total} pageSize={20} showSizeChanger={false}
          onChange={n=>{setResult(undefined);setPage(n);}}/>}
      </> : !error&&<Spin size="small" aria-label="正在读取订单明细"/>}
    </>}
  </section>;
}

export default function ReadingOrderEvidence({session,target,close,ask}:{
  session:EvidenceSession;target:OrderAnchor;close:()=>void;ask?:(focus:EvidenceFocus)=>void;
}){
  const [view,setView]=useState<View>();
  const [choice,setChoice]=useState<Choice>();
  const [navigation,setNavigation]=useState<Pick<View,"current_month"|"choices">>();
  const [error,setError]=useState("");
  const [retry,setRetry]=useState(0);
  const [details,setDetails]=useState(false);
  const backFromDetail=useRef<HTMLButtonElement|null>(null);
  const generation=useRef(0);
  const {draft,profile,datasetVersion,archive,evidenceEndpoint}=session;
  const detailsURL=evidenceEndpoint?evidenceEndpoint.replace("?", "/details?"):endpoint(draft,"/details");
  useEffect(()=>{
    const run=++generation.current;
    const controller=new AbortController();
    setView(undefined);setError("");
    const get=async()=>{
      const delivery=evidenceEndpoint?{basis:new URLSearchParams(evidenceEndpoint.split("?")[1]).get("version")||"",profile}:archive?{basis:archive.basis,profile}
        : await evidenceFetch<{basis:string;profile:string}>(
          "/api/report-reviews/"+encodeURIComponent(draft)+"/delivery-check",controller.signal);
      if(delivery.profile!==profile)throw new Error("这份依据不属于当前报告");
      const baseline=evidenceEndpoint||append(endpoint(draft),{basis:delivery.basis,...(archive?{job:archive.job}:{})});
      const initial=await evidenceFetch<View>(baseline,controller.signal);
      if(initial.profile!==profile || initial.dataset_version!==datasetVersion)
        throw new Error(archive?"成品与归档依据版本不匹配，未读取其他版本":"画布与依据使用的数据版本不同，请重新取数再核对");
      if(!choice && target.expected?.datasetVersion !== undefined && target.expected.datasetVersion !== initial.dataset_version)
        throw new Error("这个门店数字绑定的是旧数据版，请回模板重新核对");
      if(run===generation.current&&!controller.signal.aborted)
        setNavigation({current_month:initial.current_month,choices:initial.choices});
      const candidates=target.storeLabel ? initial.choices.filter(x=>x.month===initial.current_month&&x.label===target.storeLabel&&!x.label.includes(" · 门店码 ")) : [];
      const fromTable=candidates.length===1 ? candidates[0] : undefined;
      if(target.storeLabel&&!fromTable&&!choice)throw new Error("表格没有可唯一对应的门店依据。如有已核门店码，请在上方明确选择，不用全区或同名项代替");
      const selected=choice || fromTable || {month:target.month || initial.current_month,store:target.store || "",label:target.label || "全区"};
      const value=selected.month===initial.current_month && !selected.store ? initial
        : await evidenceFetch<View>(append(baseline,{month:selected.month,store:selected.store}),controller.signal);
      if(value.profile!==profile || value.basis!==delivery.basis)throw new Error("报告引用已变，请重新核对");
      if(!choice&&target.expected){
        const {field,value:shown,valid,complaints}=target.expected;
        const actual=value.point&&(field==="rate"?(value.rate===""?null:Number(value.rate)):value.point[field]);
        if(!Number.isFinite(shown)||shown!==actual||(valid!==undefined&&valid!==value.point?.valid)
          ||(complaints!==undefined&&complaints!==value.point?.complaints))
          throw new Error("选中的数字与该范围的真实依据不一致，未自动替换；请回模板重新核对");
      }
      if(run===generation.current&&!controller.signal.aborted)setView(value);
    };
    void get().catch(value=>{if(run===generation.current&&!controller.signal.aborted) {
      if(value instanceof RequestError&&[403,409].includes(value.status))setNavigation(undefined);
      setError(value instanceof Error?value.message:"暂时读取不到数字依据");
    }});
    return ()=>controller.abort();
  },[draft,profile,datasetVersion,archive,evidenceEndpoint,target,choice,retry]);
  const point=view?.point;
  const choose=target.choose;
  const choosingAmount=choose ? orderNumberAmount(choose.span.text,choose.field) : null;
  const pointAmount=point&&choose&&view
    ? choose.field==="rate"?(point.valid>0&&view.rate!==""?Number(view.rate):null):point[choose.field]
    : null;
  const canChoose=!!(view && point?.store && choosingAmount!==null && choosingAmount===pointAmount);
  const select=(value:Choice)=>{
    ++generation.current;
    setView(undefined);setError("");setDetails(false);setChoice(value);
  };
  return <Drawer open title="数字依据" placement="right" size={476} className="reading-evidence-drawer"
    rootClassName="reading-evidence-root" keyboard onClose={close}>
    {error&&<Alert type="warning" showIcon message={error} action={<Button onClick={()=>setRetry(n=>n+1)}>重试</Button>}/>}
    {!view&&!error&&<Spin size="small" aria-label="正在读取数字依据"/>}
    {navigation&&!details&&<div className="reading-evidence-choice">
      <Select aria-label="核对期次与门店" value={choice ? choice.month+"/"+choice.store : point?point.month+"/"+point.store:undefined}
        options={navigation.choices.map(c=>({value:c.month+"/"+c.store,label:c.month+" · "+c.label}))}
        onChange={value=>{const next=navigation.choices.find(c=>value===c.month+"/"+c.store);if(next)select(next);}}/>
      <small>有已核门店码时按编码区分；只有名称时按同名合计，不区分不同门店。</small>
      {((choice||point)?.month!==navigation.current_month||(choice||point)?.store)&&<Button
        onClick={()=>select({month:navigation.current_month,store:"",label:"全区"})}>回到本期全区</Button>}
    </div>}
    {view&&point&&details ? <OrderDetails key={point.month+point.store} detailsURL={detailsURL} job={archive?.job} view={view} point={point} back={()=>{
      setDetails(false);setRetry(n=>n+1);requestAnimationFrame(()=>backFromDetail.current?.focus());
    }}/> : view&&<>
      {!point ? <Alert message={evidenceEndpoint ? archivedOrderMessage(view.details) : "这期未留存可验证的依据，不使用本期数字补齐"} type="info" showIcon/> : <>
        <h3>{point.month} · {point.label}</h3>
        {point.valid ? <p className="reading-evidence-equation">{number(point.complaints)} ÷ {number(point.valid)} = <strong>{view.rate}%</strong></p>
          : <p role="status">无有效订单，投诉率不适用</p>}
        <Descriptions column={1} size="small" items={[
          {key:"source",label:"来源",children:evidenceEndpoint?"此成品生成时核对的订单":point.source==="current"?(archive?"成品生成时固定的本地台账":"本期已确认本地台账"):"归档时已确认的汇总"},
          {key:"version",label:"版本",children:evidenceEndpoint?"与选中的同一份归档成品绑定":point.source==="current"?"第 "+point.version+" 版":"未记录独立数据版本"},
          ...(point.retained_at?[{key:"saved",label:point.source==="archive"?"原件登记":"数据留存",children:point.retained_at.slice(0,10)}]:[]),
          ...(point.total===null?[]:[{key:"raw",label:"原始订单",children:number(point.total)+" 笔"}]),
          ...(point.cancelled===null?[]:[{key:"cancel",label:"排除取消",children:number(point.cancelled)+" 笔"}]),
          ...(point.source_rows===null?[]:[{key:"rows",label:"归档原始记录",children:number(point.source_rows)+" 行"}]),
          ...(point.excluded_rows===null?[]:[{key:"excluded",label:"归档排除取消",children:number(point.excluded_rows)+" 行"}]),
          ...(point.duplicate_rows?[{key:"duplicate",label:"重复记录合并",children:number(point.duplicate_rows)+" 行"}]:[]),
        ]}/>
        <p>按订单号去重，重复投诉只计一次；取消订单不进入分子或分母。</p>
        {choose ? <div aria-label="确认模板数字引用">
          <p>将“{choose.span.text}”绑定为{orderBindingLabel[choose.field]}；只绑定确认的门店和期次，不改文字。</p>
          {!canChoose&&<p role="status">{point.store?"数字与该门店的已核计算不一致":"先选择一个已核门店，不用全区代替"}</p>}
          <Button disabled={!canChoose} onClick={()=>{
            if(!canChoose)return;
            choose.onPick({...choose.span,field:choose.field,store:point.store,month:point.month,
              datasetVersion:view.dataset_version,valid:point.valid,complaints:point.complaints});
            close();
          }}>选为模板数字依据</Button>
        </div> : <Space wrap>
          {view.details==="available"?<Button ref={backFromDetail} onClick={()=>setDetails(true)}>查看订单明细</Button>
            : view.details==="temporarily_unavailable" ? <><span role="status">历史明细暂时无法读取，归档汇总仍可核对</span>
              <Button onClick={()=>setRetry(n=>n+1)}>重试读取明细</Button></>
            : <span role="status">{evidenceEndpoint?archivedOrderMessage(view.details):view.details==="historical_unavailable"
              ? (archive?"未留存可核对的原订单或原版本已失效；不会用新数据替代":"历史明细不可用；如需查单，请恢复对应版台账")
              : "无权查看订单；可联系数据负责人"}</span>}
          {ask&&point.valid>0&&<Button onClick={()=>ask({draft,basis:view.basis,month:point.month,store:point.store,label:point.month+" · "+point.label})}>在 AI 对话中追问</Button>}
        </Space>}
      </>}
    </>}
  </Drawer>;
}
