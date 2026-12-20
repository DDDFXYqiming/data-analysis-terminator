import { useState } from "react";
import { Button, Input, InputNumber, Modal } from "antd";
import type { LedgerSheet } from "../api";

export type CheckTerm = {table?:string; kind:"sum"|"rows"; column?:string;
  sign:"add"|"subtract"; where:{column:string; value:string|number}[]};
export type CheckTable = {value:string; label:string; metric:string; controls?:string[]; keys:{key:string; label:string}[]};
export const checkSlot = (li:number,si:number) => `draft:${li}:${si}`;
export function checkTableId() {
  return "ledger_" + Array.from(crypto.getRandomValues(new Uint8Array(12)), x=>x.toString(16).padStart(2,"0")).join("");
}

export type CheckRule = {
  label: string;
  control: {kind:"fixed"; value:number} | {kind:"metric"; metric:string; field?:string} | {kind:"cell"; table:string; column:string; keys:{period:string;region:string}};
  actual: {kind:"sum"; column:string} | {kind:"rows"} | {kind:"combine"; terms:CheckTerm[]};
  tolerance: number;
};

type Draft = {
  label: string;
  controlKind: "fixed" | "metric" | "cell";
  value: number | null;
  metric: string;
  controlField: string;
  controlTable: string;
  period: string;
  region: string;
  actualKind: "sum" | "rows" | "combine";
  terms: CheckTerm[];
  column: string;
  tolerance: number;
};

const blank: Draft = {label:"", controlKind:"fixed", value:null, metric:"", controlField:"", controlTable:"", period:"", region:"",
  actualKind:"sum", terms:[], column:"", tolerance:0};
const newTerm = ():CheckTerm => ({kind:"sum", sign:"add", where:[]});
const columnsOf = (sheet:LedgerSheet) => sheet.columns.filter(c=>c.key.trim() &&
    sheet.columns.filter(other=>other.key.trim()===c.key.trim()).length===1);
const MAX_VALUE = 1e14;

function read(raw: unknown): Draft[] {
  if (!Array.isArray(raw)) return [];
  return raw.filter(item=>item && typeof item==="object").map((r: Partial<CheckRule>)=>({
    label: r.label ?? "",
    controlKind: r.control?.kind ?? "fixed",
    value: r.control?.kind === "fixed" ? r.control.value : null,
    metric: r.control?.kind === "metric" ? r.control.metric : "",
    controlField: r.control?.kind === "metric" ? r.control.field ?? "" : r.control?.kind === "cell" ? r.control.column : "",
    controlTable: r.control?.kind === "cell" ? r.control.table : "",
    period: r.control?.kind === "cell" ? r.control.keys.period : "",
    region: r.control?.kind === "cell" ? r.control.keys.region : "",
    actualKind: r.actual?.kind ?? "sum",
    terms: r.actual?.kind === "combine" ? r.actual.terms : [],
    column: r.actual?.kind === "sum" ? r.actual.column : "",
    tolerance: r.tolerance ?? 0,
  }));
}

export default function LedgerReconciliation({sheet, actualMetric, definitions, tables, disabled, onChange}: {
  sheet: LedgerSheet;
  actualMetric: string;
  definitions: Record<string, Record<string, unknown>>;
  tables: CheckTable[];
  disabled: boolean;
  onChange: (rules: CheckRule[]) => boolean;
}) {
  const [rules, setRules] = useState<Draft[] | null>(null);
  const columns = columnsOf(sheet);
  const keys = (term:CheckTerm) => term.table ? tables.find(t=>t.value===term.table)?.keys ?? [] : columns;
  const validTerm = (t:CheckTerm) => (!t.table || tables.some(x=>x.value===t.table)) &&
    (t.kind==="rows" || keys(t).some(k=>k.key.trim()===t.column)) &&
    new Set(t.where.map(w=>w.column)).size===t.where.length &&
    t.where.every(w=>keys(t).some(k=>k.key.trim()===w.column) &&
      (typeof w.value==="string" ? !!w.value.trim() : Number.isFinite(w.value) && Math.abs(w.value)<=MAX_VALUE));
  const controls = Object.entries(definitions).flatMap(([id,d])=>{
    if (id===actualMetric || (d.scope ?? "default")!=="default") return [];
    const label=String(d.title || id);
    if (d.module==="count_total") return [{id,label,fields:[] as {id:string;label:string}[]}];
    const raw=d.analysis && typeof d.analysis==="object" ? d.analysis as Record<string,unknown> : d;
    if (d.module!=="aggregate" || !Array.isArray(raw.measures) ||
        Array.isArray(raw.dimensions) && raw.dimensions.length) return [];
    const fields=raw.measures.filter(m=>typeof m?.key==="string" && !!m.key)
      .map(m=>({id:"values."+m.key,label:String(m.label || m.key)}));
    return fields.length?[{id,label,fields}]:[];
  });
  const controlFields = (id:string) => controls.find(c=>c.id===id)?.fields ?? [];
  const cellTables=tables.filter(t=>t.metric!==actualMetric && t.controls?.length);
  const cellColumns=(id:string)=>cellTables.find(t=>t.value===id)?.controls??[];
  const supported = !!sheet.rows.trim() && !sheet.options.nested && !sheet.options.table_display &&
    !sheet.options.group_by && !("compose" in sheet.options);
  const saved = read(sheet.options.reconciliation);
  if (!supported && !saved.length) return null;
  const modify = (i:number, change:Partial<Draft>) =>
    setRules(raw=>raw?.map((r,n)=>n===i?{...r,...change}:r) ?? null);
  const valid = !!rules && (!rules.length || supported && new Set(rules.map(r=>r.label.trim())).size===rules.length &&
    rules.every(r=>r.label.trim() && Number.isFinite(r.tolerance) && r.tolerance>=0 && r.tolerance<=MAX_VALUE &&
      (r.actualKind==="combine" ? r.terms.length>0 && r.terms.every(validTerm) :
        r.actualKind==="rows" || columns.some(c=>c.key.trim()===r.column)) &&
      (r.controlKind==="fixed" ? r.value!==null && Number.isFinite(r.value) && Math.abs(r.value)<=MAX_VALUE
        : r.controlKind==="cell" ? cellColumns(r.controlTable).includes(r.controlField) &&
          /^[1-9][0-9]{3}-(0[1-9]|1[0-2])$/.test(r.period) && !!r.region.trim()
        : controls.some(c=>c.id===r.metric && (!c.fields.length || c.fields.some(f=>f.id===r.controlField))))));
  const apply = () => {
    if (!valid || !rules) return;
    if (onChange(rules.map(r=>({
      label:r.label.trim(), tolerance:r.tolerance,
      control:r.controlKind==="cell" ? {kind:"cell",table:r.controlTable,column:r.controlField, keys:{period:r.period,region:r.region.trim()}}
        : r.controlKind==="metric" ? {kind:"metric",metric:r.metric,...(r.controlField?{field:r.controlField}:{})}:{kind:"fixed",value:r.value!},
      actual:r.actualKind==="combine" ? {kind:"combine",terms:r.terms} :
        r.actualKind==="rows"?{kind:"rows"}:{kind:"sum",column:r.column},
    })))) setRules(null);
  };
  return <>
    <Button size="small" disabled={disabled} onClick={()=>setRules(saved)}>
      {saved.length ? `数字勾稽（${saved.length}）` : "数字勾稽"}
    </Button>
    <Modal title={`数字勾稽 · ${sheet.sheetName || "当前工作表"}`} open={rules!==null}
      onCancel={()=>setRules(null)} onOk={apply} okText="应用核对规则" cancelText="取消"
      okButtonProps={{disabled:!valid || disabled}} destroyOnHidden width={660}>
      <p>公式引用正式 Excel 的实际数据行（含续表，不含表头）。差额是台账汇总减应有量。未知或截断不报平。</p>
      {!supported && <p role="alert">只支持普通独立工作表。当前配置不兼容，请删除旧勾稽或恢复普通工作表。</p>}
      {rules?.map((r,i)=><fieldset key={i} style={{marginBottom:12, border:"1px solid #ddd", padding:8}}>
        <legend>核对项目 {i+1}</legend>
        <div style={{display:"flex",flexWrap:"wrap",gap:10}}>
          <label>项目名称 <Input size="small" aria-label="核对项目名称" maxLength={120} value={r.label}
            onChange={e=>modify(i,{label:e.target.value})}/></label>
          <label>实际汇总方式 <select aria-label="实际汇总方式" value={r.actualKind}
            onChange={e=>{
              const actualKind=e.target.value as Draft["actualKind"];
              modify(i,{actualKind,...(actualKind==="combine" && !r.terms.length ? {terms:[newTerm()]} : {})});
            }}>
            <option value="sum">按列求和</option><option value="rows">计数据行</option>
            <option value="combine">有条件或多表加减</option>
          </select></label>
          {r.actualKind==="sum" && <label>实际列 <select aria-label="实际列" value={r.column}
            onChange={e=>modify(i,{column:e.target.value})}>
            <option value="">选列</option>
            {columns.map(c=><option key={c.key.trim()} value={c.key.trim()}>{c.label || c.key}（{c.key.trim()}）</option>)}
          </select></label>}
          <label>控制来源 <select aria-label="控制来源" value={r.controlKind}
            onChange={e=>modify(i,{controlKind:e.target.value as Draft["controlKind"],controlField:""})}>
            <option value="fixed">独立固定控制值</option><option value="metric">独立方案指标</option>
            <option value="cell">独立授权表的一个单元格</option>
          </select></label>
          {r.controlKind==="fixed"
            ? <label>应有量 <InputNumber aria-label="固定应有量" size="small" value={r.value}
              min={-MAX_VALUE} max={MAX_VALUE} onChange={value=>modify(i,{value})}/></label>
            : r.controlKind === "cell" ? <>
              <label>控制表 <select aria-label="独立控制工作表" value={r.controlTable}
                onChange={e=>modify(i,{controlTable:e.target.value,controlField:""})}>
                <option value="">选授权人员／回执表</option>
                {cellTables.map(t=><option key={t.value} value={t.value}>{t.label}</option>)}
              </select></label>
              <label>控制数值列 <select aria-label="控制数值列" value={r.controlField}
                onChange={e=>modify(i,{controlField:e.target.value})}>
                <option value="">选数值列</option>
                {cellColumns(r.controlTable).map(k=><option key={k} value={k}>{cellTables.find(t=>t.value===r.controlTable)?.keys.find(c=>c.key===k)?.label || k}</option>)}
              </select></label>
              <label>账期 <Input size="small" placeholder="YYYY-MM" aria-label="控制账期" value={r.period} maxLength={7}
                onChange={e=>modify(i,{period:e.target.value})}/></label>
              <label>地区键 <Input size="small" aria-label="控制地区键" value={r.region} maxLength={120}
                onChange={e=>modify(i,{region:e.target.value})}/></label>
            </> : <><label>独立指标 <select aria-label="独立总量指标" value={r.metric}
              onChange={e=>modify(i,{metric:e.target.value,controlField:""})}>
              <option value="">选择同方案指标</option>
              {controls.map(c=><option key={c.id} value={c.id}>{c.label}（{c.id}）</option>)}
            </select></label>
              {controlFields(r.metric).length>0 && <label>控制度量
                <select aria-label="控制度量" value={r.controlField}
                  onChange={e=>modify(i,{controlField:e.target.value})}>
                  <option value="">选择无分组度量</option>
                  {controlFields(r.metric).map(f=><option key={f.id} value={f.id}>{f.label}</option>)}
                </select></label>}</>}
          <label>容差 <InputNumber aria-label="核对容差" size="small" min={0} max={MAX_VALUE}
            value={r.tolerance} onChange={tolerance=>modify(i,{tolerance:tolerance ?? 0})}/></label>
          <Button size="small" danger onClick={()=>setRules(list=>list?.filter((_,n)=>n!==i) ?? null)}>删除此核对</Button>
        </div>
        {r.actualKind==="combine" && <div>
          {r.terms.map((term,ti)=>{
            const opts=keys(term).map(c=><option key={c.key.trim()} value={c.key.trim()}>{c.label || c.key}</option>);
            const patch=(update:Partial<CheckTerm>)=>modify(i,{terms:r.terms.map((t,n)=>n===ti?{...t,...update}:t)});
            const replace=(where:CheckTerm["where"])=>patch({where});
            return <fieldset key={ti} style={{marginTop:10,padding:8}}>
              <legend>实际项 {ti+1}</legend>
              <label>加减 <select aria-label="实际项加减" value={term.sign}
                onChange={e=>patch({sign:e.target.value==="subtract"?"subtract":"add"})}>
                <option value="add">加</option><option value="subtract">减</option>
              </select></label>{" "}
              <label>工作表 <select aria-label="实际项工作表" value={term.table??""}
                onChange={e=>patch({table:e.target.value||undefined,column:undefined,where:[]})}>
                <option value="">当前工作表</option>
                {tables.map(t=><option value={t.value} key={t.value}>{t.label}</option>)}
              </select></label>{" "}
              <label>方式 <select aria-label="实际项统计方式" value={term.kind}
                onChange={e=>patch(e.target.value==="rows"?{kind:"rows",column:undefined}:{kind:"sum"})}>
                <option value="sum">按列求和</option><option value="rows">计数据行</option>
              </select></label>{" "}
              {term.kind==="sum" && <label>列 <select aria-label="实际项求和列" value={term.column??""}
                onChange={e=>patch({column:e.target.value})}><option value="">选列</option>{opts}</select></label>}
              {term.where.map((w,wi)=>{
                const set=(v:Partial<typeof w>)=>replace(term.where.map((item,index)=>index===wi?{...item,...v}:item));
                return <div key={wi} style={{display:"flex",gap:6,marginTop:6}}>
                  <select aria-label="条件列" value={w.column} onChange={e=>set({column:e.target.value})}>
                    <option value="">条件列</option>{opts}
                  </select>
                  <select aria-label="条件值类型" value={typeof w.value}
                    onChange={e=>set({value:e.target.value==="number"?0:""})}>
                    <option value="string">匹配文字</option><option value="number">等于数字</option>
                  </select>
                  {typeof w.value==="number"
                    ? <InputNumber aria-label="条件数字" min={-MAX_VALUE} max={MAX_VALUE} value={w.value}
                      onChange={v=>set({value:v??0})}/>
                    : <Input aria-label="条件文字" value={w.value} maxLength={120} onChange={e=>set({value:e.target.value})}/>}
                  <Button size="small" onClick={()=>replace(term.where.filter((_,n)=>wi!==n))}>删除条件</Button>
                </div>;
              })}
              <Button size="small" disabled={term.where.length>=3}
                onClick={()=>replace([...term.where,{column:"",value:""}])}>添加相等条件</Button>
              <Button size="small" onClick={()=>modify(i,{terms:r.terms.filter((_,n)=>n!==ti)})}>移除实际项</Button>
            </fieldset>;
          })}
          <Button size="small" disabled={r.terms.length>=12}
            onClick={()=>modify(i,{terms:[...r.terms,newTerm()]})}>加一个实际项</Button>
        </div>}
      </fieldset>)}
      <Button size="small" disabled={!supported || (rules?.length ?? 0)>=100}
        onClick={()=>setRules(list=>[...(list ?? []), {...blank}])}>新增核对项目</Button>
    </Modal>
  </>;
}
