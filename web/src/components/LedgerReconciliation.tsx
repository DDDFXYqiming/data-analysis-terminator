import { useState } from "react";
import { Button, Input, InputNumber, Modal } from "antd";
import type { LedgerSheet } from "../api";

type Rule = {
  label: string;
  control: {kind:"fixed"; value:number} | {kind:"metric"; metric:string};
  actual: {kind:"sum"; column:string} | {kind:"rows"};
  tolerance: number;
};

type Draft = {
  label: string;
  controlKind: "fixed" | "metric";
  value: number | null;
  metric: string;
  actualKind: "sum" | "rows";
  column: string;
  tolerance: number;
};

const blank: Draft = {label:"", controlKind:"fixed", value:null, metric:"",
  actualKind:"sum", column:"", tolerance:0};
const MAX_VALUE = 1e14;

function read(raw: unknown): Draft[] {
  if (!Array.isArray(raw)) return [];
  return raw.filter(item=>item && typeof item==="object").map((r: Partial<Rule>)=>({
    label: r.label ?? "",
    controlKind: r.control?.kind === "metric" ? "metric" : "fixed",
    value: r.control?.kind === "fixed" ? r.control.value : null,
    metric: r.control?.kind === "metric" ? r.control.metric : "",
    actualKind: r.actual?.kind === "rows" ? "rows" : "sum",
    column: r.actual?.kind === "sum" ? r.actual.column : "",
    tolerance: r.tolerance ?? 0,
  }));
}

export default function LedgerReconciliation({sheet, actualMetric, definitions, disabled, onChange}: {
  sheet: LedgerSheet;
  actualMetric: string;
  definitions: Record<string, Record<string, unknown>>;
  disabled: boolean;
  onChange: (rules: Rule[]) => void;
}) {
  const [rules, setRules] = useState<Draft[] | null>(null);
  const columns = sheet.columns.filter(c=>c.key.trim() &&
    sheet.columns.filter(other=>other.key.trim()===c.key.trim()).length===1);
  const controls = Object.entries(definitions).filter(([key, d])=>key!==actualMetric &&
    d.module==="count_total" && (d.scope ?? "default")==="default");
  const supported = !!sheet.rows.trim() && !sheet.options.nested && !sheet.options.table_display &&
    !sheet.options.group_by && !("compose" in sheet.options);
  const saved = read(sheet.options.reconciliation);
  if (!supported && !saved.length) return null;
  const modify = (i:number, change:Partial<Draft>) =>
    setRules(raw=>raw?.map((r,n)=>n===i?{...r,...change}:r) ?? null);
  const valid = !!rules && (!rules.length || supported && new Set(rules.map(r=>r.label.trim())).size===rules.length &&
    rules.every(r=>r.label.trim() && Number.isFinite(r.tolerance) && r.tolerance>=0 && r.tolerance<=MAX_VALUE &&
      (r.actualKind==="rows" || columns.some(c=>c.key.trim()===r.column)) &&
      (r.controlKind==="fixed" ? r.value!==null && Number.isFinite(r.value) && Math.abs(r.value)<=MAX_VALUE
        : controls.some(([id])=>id===r.metric))));
  const apply = () => {
    if (!valid || !rules) return;
    onChange(rules.map(r=>({
      label:r.label.trim(), tolerance:r.tolerance,
      control:r.controlKind==="metric"?{kind:"metric",metric:r.metric}:{kind:"fixed",value:r.value!},
      actual:r.actualKind==="rows"?{kind:"rows"}:{kind:"sum",column:r.column},
    })));
    setRules(null);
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
            onChange={e=>modify(i,{actualKind:e.target.value==="rows"?"rows":"sum"})}>
            <option value="sum">按列求和</option><option value="rows">计数据行</option>
          </select></label>
          {r.actualKind==="sum" && <label>实际列 <select aria-label="实际列" value={r.column}
            onChange={e=>modify(i,{column:e.target.value})}>
            <option value="">选列</option>
            {columns.map(c=><option key={c.key.trim()} value={c.key.trim()}>{c.label || c.key}（{c.key.trim()}）</option>)}
          </select></label>}
          <label>控制来源 <select aria-label="控制来源" value={r.controlKind}
            onChange={e=>modify(i,{controlKind:e.target.value==="metric"?"metric":"fixed"})}>
            <option value="fixed">独立固定控制值</option><option value="metric">独立总量指标</option>
          </select></label>
          {r.controlKind==="fixed"
            ? <label>应有量 <InputNumber aria-label="固定应有量" size="small" value={r.value}
              min={-MAX_VALUE} max={MAX_VALUE} onChange={value=>modify(i,{value})}/></label>
            : <label>独立总量指标 <select aria-label="独立总量指标" value={r.metric}
              onChange={e=>modify(i,{metric:e.target.value})}>
              <option value="">选择同方案指标</option>
              {controls.map(([key,d])=><option key={key} value={key}>{String(d.title || key)}（{key}）</option>)}
            </select></label>}
          <label>容差 <InputNumber aria-label="核对容差" size="small" min={0} max={MAX_VALUE}
            value={r.tolerance} onChange={tolerance=>modify(i,{tolerance:tolerance ?? 0})}/></label>
          <Button size="small" danger onClick={()=>setRules(list=>list?.filter((_,n)=>n!==i) ?? null)}>删除此核对</Button>
        </div>
      </fieldset>)}
      <Button size="small" disabled={!supported || (rules?.length ?? 0)>=100}
        onClick={()=>setRules(list=>[...(list ?? []), {...blank}])}>新增核对项目</Button>
    </Modal>
  </>;
}
