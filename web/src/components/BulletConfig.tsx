import { Input,InputNumber,Select } from "antd";
import type { ComponentType,ReactNode } from "react";
import type { Row } from "../chartData";
type Option={value:string;label:string;title?:string};
type Props={cfg:Row;labels:Option[];numbers:Option[];onChange:(patch:Row)=>void;
  Field:ComponentType<{label:string;hint?:string;children:ReactNode}>};
export function BulletConfig({cfg,labels,numbers,onChange,Field}:Props){
  const bind=(key:string,label:string,options:Option[],fallback?:string)=><Field key={key} label={label}>
    <Select size="small" aria-label={label} allowClear={!fallback} value={String(cfg[key]||fallback||"")||undefined}
      onChange={v=>onChange({[key]:v||""})} options={options} style={{width:"100%"}} />
  </Field>;
  const num=(key:string,label:string)=><Field key={key} label={label} hint="未绑定对应字段时才使用；留空不画。">
    <InputNumber size="small" aria-label={label} value={typeof cfg[key]==="number"?cfg[key]:null} onChange={v=>onChange({[key]:v})} />
  </Field>;
  return <>
    {bind("bullet_label","实绩对象字段",labels,"key")}
    {bind("bullet_actual","实绩数值字段",numbers)}
    {bind("bullet_target","计划目标字段",numbers)}
    {!cfg.bullet_target&&num("bullet_fixed_target","固定目标值")}
    {bind("bullet_direction","达标方向",[{value:"higher",label:"越高越好"},{value:"lower",label:"越低越好"}],"higher")}
    {bind("bullet_sort","对象排序",[{value:"source",label:"来源顺序"},{value:"gap",label:"待改善量从大到小"},{value:"delta",label:"实绩减目标从小到大"}],"source")}
    {bind("bullet_lo","区间下界字段",numbers)}
    {!cfg.bullet_lo&&num("bullet_fixed_lo","固定区间下界")}
    {bind("bullet_hi","区间上界字段",numbers)}
    {!cfg.bullet_hi&&num("bullet_fixed_hi","固定区间上界")}
    <Field label="子弹图单位"><Input size="small" aria-label="子弹图单位" value={String(cfg.bullet_unit||"")}
      onChange={e=>onChange({bullet_unit:e.target.value})} /></Field>
  </>;
}
