import { Input, InputNumber, Select, Switch } from "antd";
import type { ComponentType, ReactNode } from "react";
import { boxKeys, boxLabels, boxOutliers } from "../distributionChart";
import type { Row } from "../chartData";

type Option={value:string;label:string;title?:string};
type Props={cfg:Row;rows:Row[];labels:Option[];numbers:Option[];onChange:(patch:Row)=>void;
  Field:ComponentType<{label:string;hint?:string;children:ReactNode}>};
export function DistributionConfig({cfg,rows,labels,numbers,onChange,Field}:Props){
  const change=(key:string)=>(v:unknown)=>onChange({[key]:v});
  const select=(key:string,label:string,options:Option[],fallback?:string,hint?:string)=>
    <Field label={label} key={key} hint={hint}><Select aria-label={label} size="small" allowClear={!fallback}
      style={{width:"100%"}} value={typeof cfg[key]==="string"&&cfg[key]?String(cfg[key]):fallback}
      onChange={change(key)} options={options} /></Field>;
  const description=(key:string,label:string,hint?:string)=><Field label={label} key={key} hint={hint}>
    <Input size="small" aria-label={label} value={String(cfg[key]??"")} onChange={e=>change(key)(e.target.value)} />
  </Field>;
  const names=(values:string[])=>values.map(value=>({value,label:value}));
  const outliers=Array.from(new Set(rows.flatMap(r=>Object.keys(r)))).filter(k=>rows.some(r=>r[k]!=null&&boxOutliers(r[k])?.length));
  return <>
    {cfg.chart_type==="histogram"?<>
      {select("hist_source","频数来源",[{value:"rows",label:"原始数值"},{value:"buckets",label:"已有区间桶"}],"rows")}
      {cfg.hist_source==="buckets"?<>
        {select("hist_from","桶下界字段",numbers,"from")}
        {select("hist_to","桶上界字段",numbers,"to")}
        {select("hist_count","桶频数字段",numbers,"doc_count")}
        <Field label="确认来源省略空箱" hint="只为范围内被来源省略的空箱补 0；无法确认或有截断不补。">
          <Switch size="small" aria-label="确认来源省略空箱" checked={cfg.hist_fill_empty===true} onChange={change("hist_fill_empty")} />
        </Field>
        {description("hist_valid_total","来源有效样本量","选填字段路径，如 stats.count；必须与桶的计数口径相同。")}
        {description("hist_all_total","来源总样本量","选填字段路径；未提供时不猜缺失量。")}
      </>:<>
        {select("hist_value","分箱数值字段",numbers)}
        {([["hist_start","起点",0],["hist_width","箱宽",10],["hist_bins","箱数",3]] as const).map(([key,label,fallback])=>
          <Field label={label} key={key}><InputNumber size="small" aria-label={label} value={Number(cfg[key]??fallback)}
            min={key==="hist_bins"?1:undefined} max={key==="hist_bins"?80:undefined} precision={key==="hist_bins"?0:undefined}
            onChange={change(key)} /></Field>)}
      </>}
    </>:<>
      {select("box_label","箱线组别",labels,"key")}
      {boxKeys.map((key,i)=>select(key,boxLabels[i]+"字段",numbers))}
      {select("box_n","箱线样本量",numbers)}
      {select("box_outliers","异常点字段",names(outliers),undefined,"可选；接受数值或数值数组，不推算。")}
      {select("box_rule","须线来源",names(["来源给定","样本范围","1.5 倍四分位距"]),"来源给定","仅标注数据来源的口径，不重新计算。")}
    </>}
    {description("dist_unit","分布数值单位")}
  </>;
}
