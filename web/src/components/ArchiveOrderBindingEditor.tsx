import { useState } from "react";
import { Button, Select, Space } from "antd";
import {
  archiveOrderBinding, boundTextSignature, orderBindingLabel, orderNumberAmount, orderNumberSpans, storedOrderNumber,
  ARCHIVE_ORDER_BINDING_INVALID, type OrderBindingField,
} from "../archiveOrderBinding";
import type { Block } from "../types";
import type { OrderAnchor } from "./ReadingOrderEvidence";

export type OpenBindingEvidence = (target: OrderAnchor, source: HTMLElement) => void;

export default function ArchiveOrderBindingEditor({
  block, metricIds, open, patch,
}: {
  block: Block;
  metricIds: ReadonlySet<string>;
  open: OpenBindingEvidence;
  patch: (value: Record<string, unknown>) => void;
}) {
  const [configuring, setConfiguring] = useState(false);
  const [field, setField] = useState<OrderBindingField>("rate");
  const [start,setStart] = useState<number>();
  const parts=archiveOrderBinding(block,metricIds);
  const typed=storedOrderNumber(block);
  const spans=orderNumberSpans(String(block.config.text??"")).filter(s=>orderNumberAmount(s.text,field)!==null);
  const span=spans.find(s=>s.start===start);
  if(!parts && block.type!=="text") return null;
  return <div aria-label="模板数字依据">
    {parts?.map((part,i)=>"field" in part && <Space key={i} wrap>
      {part.state==="ready" ? <>
        <span>已绑定{orderBindingLabel[part.field]} · {part.text}</span>
        <Button size="small" onClick={evt=>open({label:orderBindingLabel[part.field],
          expected:{field:part.field,value:part.amount}},evt.currentTarget)}>核对绑定来源</Button>
      </> : <span role="status">{orderBindingLabel[part.field]} · {part.text}</span>}
    </Space>)}
    {typed.attached&&<Space wrap>
      {typed.binding ? <>
        <span>已绑定门店{orderBindingLabel[typed.binding.field]} · {typed.binding.month} · {typed.binding.text}</span>
        <Button size="small" onClick={evt=>{
          const b=typed.binding!;
          open({label:"已选门店",month:b.month,store:b.store,
            expected:{field:b.field,value:orderNumberAmount(b.text,b.field)!,datasetVersion:b.datasetVersion,
              valid:b.valid,complaints:b.complaints}},evt.currentTarget);
        }}>核对绑定来源</Button>
      </> : <span role="status">{ARCHIVE_ORDER_BINDING_INVALID}</span>}
      <Button size="small" onClick={()=>patch({archive_order_number:null})}>移除门店数字绑定</Button>
    </Space>}
    {!parts && block.type==="text" && <Space wrap>
      <Button size="small" onClick={()=>setConfiguring(x=>!x)} aria-expanded={configuring}>
        {typed.attached?"重新绑定门店数字":"绑定门店数字"}
      </Button>
      {configuring&&<>
        <Select size="small" aria-label="绑定字段" value={field} options={Object.entries(orderBindingLabel).map(([value,label])=>({value,label}))}
          onChange={v=>{setField(v as OrderBindingField);setStart(undefined);}}/>
        <Select size="small" aria-label="要绑定的文字数字" value={span?.start} placeholder="选择原文数字"
          options={spans.map((s,i)=>({value:s.start,label:`第 ${i+1} 处 · ${s.text}`}))} onChange={setStart}/>
        <Button size="small" disabled={!span} onClick={evt=>{
          if(!span)return;
          open({label:"选择门店数字依据",choose:{span,field,onPick:binding=>{
            patch({archive_order_number:{...binding,textSignature:boundTextSignature(String(block.config.text??""))}});setConfiguring(false);
          }}},evt.currentTarget);
        }}>选择期次和门店</Button>
      </>}
    </Space>}
  </div>;
}
