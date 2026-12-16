import { Input, Select } from "antd";
import type { ComponentType, ReactNode } from "react";
import type { Row } from "../chartData";

type Option={value:string;label:string;title?:string};
type Props={cfg:Row;labels:Option[];numbers:Option[];onChange:(patch:Row)=>void;
  Field:ComponentType<{label:string;hint?:string;children:ReactNode}>};
export function StateGridConfig({cfg,labels,numbers,onChange,Field}:Props) {
  const select=(key:string,label:string,options:Option[],fallback:string)=>
    <Field label={label} key={key}><Select aria-label={label} size="small" style={{width:"100%"}} value={String(cfg[key]||fallback)}
      options={options} onChange={v=>onChange({[key]:v})} /></Field>;
  return cfg.chart_type==="calendar"?<>
    {select("cal_date","业务日期字段",labels,"date")}
    {select("cal_value","每日数值字段",numbers,"value")}
    {([["cal_from","日历开始"],["cal_to","日历结束"],["cal_cutoff","观察截止"]] as const).map(([key,label])=><Field key={key} label={label}
      hint={key==="cal_cutoff"?"留空采用来源截止；无来源截止时按 UTC 日期。":undefined}>
        <Input aria-label={label} type="date" size="small" value={String(cfg[key]||"")} onChange={e=>onChange({[key]:e.target.value})} />
    </Field>)}
    {select("cal_week","自然周起点",[{value:"mon",label:"周一"},{value:"sun",label:"周日"}],"mon")}
  </>:<>
    {select("cohort_group","入组月份字段",labels,"cohort")}
    {select("cohort_age","相对月龄字段",numbers,"age")}
    {select("cohort_size","原组人数字段",numbers,"cohort_size")}
    {select("cohort_count","回访人数字段",numbers,"retained")}
    {select("cohort_status","观察状态字段",labels,"observation_status")}
    {select("cohort_display","留存显示方式",[{value:"rate",label:"留存率"},{value:"count",label:"回访人数"}],"rate")}
  </>;
}
