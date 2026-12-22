import { InputNumber, Select, Switch } from "antd";

type Form = Record<string, unknown>;
type Props = { draft: Form; definitions: Record<string, Form>; owner: string; busy: boolean; change: (v:Form)=>void };
const array = (v:unknown): Form[] => Array.isArray(v) ? v.filter(x=>x && typeof x==="object") : [];
const itemKey = (v:Form) => typeof v.key==="string" ? v.key : "";
const keys = (d:Form) => array(d.dimensions).map(itemKey).filter(Boolean);
const countOps = new Set(["count","sum"]);
const measure = (d:Form, val:unknown) => array(d.measures).find(m=>m.key===val);
const option = (value:string) => ({value,label:value});
const based = (defs:Record<string,Form>, value:unknown) => typeof value==="string" ? defs[value] ?? {} : {};
const comparisonKeys = new Set(["adjacent_periods","adjacent_keys","adjacent_reporting_keys","adjacent_period_key",
  "adjacent_value","adjacent_receipt_count","adjacent_reported","adjacent_unit","adjacent_threshold_pct","adjacent_flag_first"]);

export function adjacentParams(draft:Form) {
  return Object.fromEntries(Object.entries(draft).filter(([key,value])=>comparisonKeys.has(key)&&value!=null));
}

export function adjacentInputs(draft:Form) {
  const facts=draft.adjacentFactId, reporting=draft.adjacentReportId;
  if(typeof facts!=="string" || typeof reporting!=="string" || facts===reporting
    || !draft.adjacent_period_key || !draft.adjacent_value || !draft.adjacent_receipt_count || !draft.adjacent_reported
    || !draft.adjacent_unit || !Array.isArray(draft.adjacent_keys) || !draft.adjacent_keys.length
    || !Array.isArray(draft.adjacent_reporting_keys) || !draft.adjacent_reporting_keys.length
    || draft.adjacent_receipt_count===draft.adjacent_reported) return undefined;
  return {facts,reporting};
}

export function AdjacentPeriodFields({draft,definitions,owner,busy,change}:Props) {
  const facts=based(definitions,draft.adjacentFactId), report=based(definitions,draft.adjacentReportId);
  const options=Object.entries(definitions).filter(([id,d]) => id!==owner && d.module==="aggregate" && !d.limit
    && keys(d).length>=2 && array(d.measures).length>0).map(([id,d])=>({value:id,label:String(d.title || id)}));
  const periods=keys(facts).filter(k=>keys(report).includes(k));
  const patch=(v:Form)=>change({...draft,...v});
  const sources=(key:string,value:string|undefined) => patch({[key]:value,adjacent_keys:undefined,
    adjacent_reporting_keys:undefined,adjacent_period_key:undefined,
    ...(key==="adjacentFactId"?{adjacent_value:undefined,adjacent_unit:undefined}:
      {adjacent_receipt_count:undefined,adjacent_reported:undefined})});
  function period(value:string) {
    const reportKeys=keys(report).filter(k=>k!==value);
    const factKeys=keys(facts).filter(k=>k!==value);
    const valid=reportKeys.length>0 && reportKeys.every(k=>factKeys.includes(k));
    patch({adjacent_period_key:value,adjacent_reporting_keys:valid?reportKeys:undefined,
      adjacent_keys:valid?[...reportKeys,...factKeys.filter(k=>!reportKeys.includes(k))]:undefined});
  }
  type Entry = [string,string,{value:string,label:string}[],(v:string)=>void];
  const entries:Entry[]=[
    ["相邻周期事实指标","adjacentFactId",options.filter(o=>o.value!==draft.adjacentReportId),v=>sources("adjacentFactId",v)],
    ["相邻周期回执指标","adjacentReportId",options.filter(o=>o.value!==draft.adjacentFactId),v=>sources("adjacentReportId",v)],
    ["相邻周期账期列","adjacent_period_key",periods.map(option),period],
    ["相邻周期数量列","adjacent_value",array(facts.measures).filter(m=>countOps.has(String(m.op)) && typeof m.unit==="string"
      && m.unit && !["%","％","百分点"].includes(m.unit)).map(m=>({value:itemKey(m),label:`${itemKey(m)}（${m.unit}）`})),
      v=>patch({adjacent_value:v,adjacent_unit:measure(facts,v)?.unit})],
    ["每月报送回执行数","adjacent_receipt_count",array(report.measures).filter(m=>m.op==="count" && !m.field && !array(m.where).length).map(m=>option(itemKey(m))),
      v=>patch({adjacent_receipt_count:v})],
    ["每月明确已报数量","adjacent_reported",array(report.measures).filter(m=>itemKey(m)!==draft.adjacent_receipt_count
      && m.op==="sum" && !array(m.where).length).map(m=>option(itemKey(m))),v=>patch({adjacent_reported:v})],
  ];
  return <fieldset className="measure-options">
    <legend>按相邻自然月对齐完整结果</legend>
    <p className="metric-note">先保存两个不限行的通用聚合。账期列需同名、形如 YYYY-MM；回执键需包含在事实键中。</p>
    {entries.map(([label,key,opts,update])=><label key={key}>{label}
      <Select size="small" aria-label={label} value={draft[key] as string|undefined} options={opts} disabled={busy}
        style={{width:"100%"}} onChange={update} placeholder="选择已发布列或指标"/>
    </label>)}
    {Array.isArray(draft.adjacent_keys) && Array.isArray(draft.adjacent_reporting_keys) &&
      <p className="metric-note">事实身份：{draft.adjacent_keys.join(" × ")}；回执范围：{draft.adjacent_reporting_keys.join(" × ")}。每组月只有一份回执，1 已报、0 缺报，无回执不补零。</p>}
    {draft.adjacent_period_key && !draft.adjacent_reporting_keys ? <p className="metric-error" role="alert">回执必须按事实中已发布的同名键分组，不能自行猜测配对。</p> : null}
    <label>环比绝对值严格大于（%）
      <InputNumber aria-label="环比绝对值阈值" value={typeof draft.adjacent_threshold_pct==="number"?draft.adjacent_threshold_pct:25}
        min={0} max={100000} disabled={busy} onChange={v=>patch({adjacent_threshold_pct:v??25})}/>
    </label>
    <label>首次出现纳入规则
      <Switch aria-label="首次出现纳入规则" checked={draft.adjacent_flag_first!==false} disabled={busy}
        onChange={v=>patch({adjacent_flag_first:v})}/>
    </label>
  </fieldset>;
}
