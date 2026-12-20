import { Input, InputNumber, Switch } from "antd";
import { isRow } from "../chartData";
import { joinMonthLayout } from "../tableViews";
import type { TablePropertyField } from "./TableOutputEditor";

export function TableViewEditor({value,fields,joinView,update,Field}:{value:unknown;fields:string[];joinView?:unknown;update:(v:Record<string,unknown>)=>void;Field:TablePropertyField}) {
  const cfg=isRow(value)?value:{};
  const mode=String(cfg.mode||"");
  const join=joinMonthLayout(joinView)??{};
  const joinKeys=Array.isArray(join.keys)?join.keys.filter((k):k is string=>typeof k==="string"):[];
  const joinMeasures=Array.isArray(join.measures)?join.measures.filter((k):k is string=>typeof k==="string"):[];
  const pickedMeasures=Array.isArray(cfg.month_measures)?cfg.month_measures:[];
  const canRotate=joinKeys.length>=2&&joinMeasures.length>0;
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
    {select("mode","表格展示",[["","普通表格"],["period","同环比对照"],["target","目标达成对照"],["groups","分组小计"],...(canRotate||mode==="join_months"?[["join_months","按月展开关联结果"]]:[])],"")}
    {mode==="join_months"&&<>
      {canRotate?<>
        {select("month_key","展开月份键",[["","请选择 YYYY-MM 月份键"],...joinKeys.map(k=>[k,k])],"")}
        <Field label="展开度量（最多三列）">
          {joinMeasures.map(k=><label key={k}>
            <input type="checkbox" aria-label={`月列度量 ${k}`} checked={pickedMeasures.includes(k)}
              disabled={!pickedMeasures.includes(k)&&pickedMeasures.length>=3}
              onChange={e=>set("month_measures", e.target.checked?[...pickedMeasures,k]:pickedMeasures.filter(m=>m!==k))}/>{k}
          </label>)}
        </Field>
      </>:<p role="status">未取得完整复合键关联结果，请重新取真实数据。</p>}
      <p className="ins-hint ins-table-hint">同一对象的其他键保留；按真实月份扩列，缺报留空，真实零保留，不重新计算或汇总。Excel 原长表仍可独立输出全部返回行。</p>
    </>}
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
