import {useRef, useState} from "react";
import {Button} from "antd";
import ReadingOrderEvidence, {archivedOrderMessage, type OrderAnchor, type OrderEvidenceView} from "./ReadingOrderEvidence";

async function lookup<T>(path:string) {
  const response=await fetch(path,{cache:"no-store"});
  if(!response.ok)throw response.status;
  return await response.json() as T;
}

export default function HistoryOrderLink({profile,archive,filename,version}: {profile:string;archive:string;filename:string;version?:string}) {
  const [state,setState]=useState<{url?:string; result?:OrderEvidenceView; message?:string}>();
  const [target,setTarget]=useState<OrderAnchor>();
  const [loading,setLoading]=useState(false);
  const source=useRef<HTMLButtonElement>(null);
  const base="/api/profiles/"+encodeURIComponent(profile);
  async function check() {
    setLoading(true);
    try {
      if(!version) {
        setState({message:"这份旧成品没有可核验的同版明细，原文仍可查看"});
        return;
      }
      const url=base+"/history-order-evidence?"+new URLSearchParams({archive,filename,version});
      const result=await lookup<OrderEvidenceView>(url);
      setState({url,result});
      if(result.point)setTarget({month:result.current_month,label:"全区"});
    } catch (error) {
      setState({message:error===401||error===403?"此归档当前不可用于核对订单":error===409?"这份成品的版本已变化，请收起后重新预览":error===404?
        "这份旧成品没有可核验的同版明细，原文仍可查看":"历史依据暂时无法核对，原文仍可查看"});
    } finally {setLoading(false);}
  }
  const point=state?.result?.point;
  return <div className="history-file-preview-head">
    <Button ref={source} type="link" loading={loading} onClick={()=>void check()}>
      {point&&state?.result?.rate?state.result.rate+"% · 查看依据":"查看数字依据"}
    </Button>
    {!point&&(state?.message||state?.result)&&<span role="status">{state.message||archivedOrderMessage(state.result!.details)}</span>}
    {target&&state?.url&&<ReadingOrderEvidence
      session={{draft:"",profile,datasetVersion:0,evidenceEndpoint:state.url}}
      target={target} close={()=>{setTarget(undefined);requestAnimationFrame(()=>source.current?.focus());}}/>}
  </div>;
}
