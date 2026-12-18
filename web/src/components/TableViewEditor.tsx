import { Input, InputNumber, Switch } from "antd";
import { isRow } from "../chartData";
import type { TablePropertyField } from "./TableOutputEditor";

export function TableViewEditor({value,fields,update,Field}:{value:unknown;fields:string[];update:(v:Record<string,unknown>)=>void;Field:TablePropertyField}) {
  const cfg=isRow(value)?value:{};
  const mode=String(cfg.mode||"");
  const set=(key:string,v:unknown)=>update({...cfg,[key]:v});
  const toggle=(key:string,title:string,checked=true)=><Field label={title} key={key}>
    <Switch size="small" aria-label={title} checked={Boolean(cfg[key]??checked)} onChange={v=>set(key,v)}/>
  </Field>;
  const select=(key:string,title:string,choices:string[][],fallback:string)=><Field label={title} key={key}>
    <select className="ins-table-native" aria-label={title} value={String(cfg[key]??fallback)} onChange={e=>key==="mode"?update({mode:e.target.value}):set(key,e.target.value)}>
      {choices.map(([v,label])=><option key={v} value={v}>{label}</option>)}
    </select>
  </Field>;
  return <>
    {select("mode","表格展示",[["","普通表格"],["period","同环比对照"],["target","目标达成对照"],["groups","分组小计"]],"")}
    {mode==="period"&&<>
      {select("format","本期与基期格式",[["count","数量"],["money","金额"],["percent","百分比（25 表示 25%）"]],"count")}
      {toggle("year_first","同比在前",false)}
      {toggle("base","显示基期和基值")}
      {toggle("delta","显示差额")}
      <div className="ins-hint ins-table-hint">读取周期对比的已对齐结果。比例差额用百分点，增幅用百分比。</div>
    </>}
    {mode==="target"&&<>
      <Field label="默认单位"><Input size="small" aria-label="默认单位" value={String(cfg.unit??"")} maxLength={16}
        onChange={e=>set("unit",e.target.value)} placeholder="来源未注明时使用"/></Field>
      {toggle("total","显示合计与逐组待改善")}
      <div className="ins-hint ins-table-hint">使用目标达成结果。差额始终是实际减目标，合计沿用上游全部完整配对组。</div>
    </>}
    {mode==="groups"&&<>
      {[["group","分组列","region"],["kind","行类型列","row_kind"],["name","明细名称列","store"],["value","数值列","amount"]].map(([key,title,fallback])=>{
        const current=String(cfg[key]??fallback);
        const choices=fields.map(f=>[f,f]);
        if(!fields.includes(current))choices.unshift([current,"待绑定 · "+current]);
        return select(key,title,choices,fallback);
      })}
      {select("sort","组内排序",[["desc","数值降序"],["asc","数值升序"],["source","来源顺序"]],"desc")}
      <Field label="每组最多"><InputNumber size="small" aria-label="每组最多展示" min={1} precision={0} value={typeof cfg.top==="number"?cfg.top:null}
        placeholder="全部明细" onChange={v=>set("top",v)}/></Field>
      {toggle("subtotal","显示分组小计")}
      {toggle("total","显示末尾总计")}
      <div className="ins-hint ins-table-hint">行类型须为明细、小计、总计或 detail、subtotal、total。筛选和限行只影响明细，合计仍取来源全组与全量。</div>
    </>}
    {!!mode&&<div className="ins-hint ins-table-hint">切回普通表格可恢复原列定义。</div>}
  </>;
}
