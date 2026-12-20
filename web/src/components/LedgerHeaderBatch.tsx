import { useRef, useState } from "react";
import { Button, Checkbox, Input, InputNumber, Modal, Select } from "antd";
import type { Ledger } from "../api";
import type { FieldChoices } from "../ledgerFieldChoices";
import type { HeaderSource } from "../ledgerHeaderWorkbook";
import { LedgerHeaderReviewPanel, useHeaderReview, type HeaderDeadline } from "./LedgerHeaderReview";
import { applyHeaderLedgers, headerReplacementFields, headerReplacementTargets, parseHeaderMappings, planHeaderLedgers, type HeaderMapping, type HeaderSelection } from "../ledgerHeaderPlan";

export default function LedgerHeaderBatch({ drafts, savedKeys, definitions, fields, protectedNames, scope, toConfig, close, apply }: {
  drafts: Ledger[];
  savedKeys: Set<string>;
  definitions: Record<string, Record<string, unknown>>;
  fields: (metric:string)=>FieldChoices;
  protectedNames: Set<string>;
  scope: HeaderDeadline;
  toConfig: (rows:Ledger[])=>Record<string,unknown>;
  close: () => void;
  apply: (next:Ledger[], token:string)=>void;
}) {
  const stale = scope.disabled;
  const [book, setBook] = useState<HeaderSource>();
  const [heads, setHeads] = useState(new Map<string,HeaderSelection>());
  const [mappings, setMappings] = useState(new Map<string,HeaderMapping>());
  const [current, select] = useState("");
  const [paste, setPaste] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const version = useRef(0);
  const map = mappings.get(current) ?? {sheet:current};
  const headings = heads.get(current);
  const replacements = headerReplacementTargets(drafts,protectedNames,savedKeys);
  const original = replacements.find(item=>item.ledger.key===map.replaceLedger)?.ledger;
  const metric = original?.metric ?? map.metric;
  const rows = original?.sheets[0]?.rows ?? map.rows;
  const options = fields(metric ?? "").groups;
  const keys = headerReplacementFields(options.get(rows ?? ""),original?.sheets[0]) ?? [];
  const plan = planHeaderLedgers(book?.sheets ?? [], heads, mappings, drafts, protectedNames, definitions, fields, savedKeys);
  const state = plan.find(row=>row.sheet===current);
  const selected = plan.filter(row=>row.selected);
  const ready = selected.length > 0 && selected.every(row=>!!row.ledger);
  const intentionallyChanged = new Set(selected.map(row=>row.ledger?.key));
  const candidates = ready ? applyHeaderLedgers(drafts,selected.map(row=>row.ledger!))
    .filter(item=>intentionallyChanged.has(item.key)) : [];
  const review = useHeaderReview(scope, ready ? toConfig(candidates) : undefined,
    JSON.stringify(selected.map(row=>[row.sheet,mappings.get(row.sheet)])));
  const token = review.visible?.headerReviewToken;
  const patch = (change:Partial<HeaderMapping>) => setMappings(prior => new Map(prior).set(current,
    {...prior.get(current), sheet:current, confirmed:false, ...change}));
  const patchColumn = (position:string, item:NonNullable<HeaderMapping["columns"]>[string]) =>
    patch({columns:{...map.columns, [position]:item}});
  async function openFile(file:File) {
    const token = ++version.current;
    setBusy(true); setError(""); setBook(undefined); setMappings(new Map()); setHeads(new Map());
    try {
      const {readHeaderWorkbook} = await import("../ledgerHeaderWorkbook");
      const parsed = await readHeaderWorkbook(file);
      if (token !== version.current) return;
      setBook(parsed); select(parsed.sheets[0]); setPaste("");
    } catch (e) { if (token === version.current) setError(e instanceof Error ? e.message : "无法读取工作簿"); }
    finally { if (token === version.current) setBusy(false); }
  }
  async function read(all:boolean) {
    if (!book || busy) return;
    setBusy(true); setError("");
    const token = version.current;
    const next = new Map(heads);
    try {
      for (const name of all ? book.sheets : [current]) {
        const row = mappings.get(name)?.headerRow ?? 1;
        try { next.set(name,{row,cells:await book.header(name,row)}); }
        catch (e) { next.set(name,{row,cells:[],error:e instanceof Error ? e.message : "不能读取表头"}); }
        if (token !== version.current) return;
      }
      setHeads(next);
    } finally { if (token === version.current) setBusy(false); }
  }
  const importMappings = () => {
    if (!book) return;
    try {
      const parsed = parseHeaderMappings(paste,book.sheets);
      setMappings(old=>new Map([...old, ...parsed.map(item => [item.sheet,item] as const)])); setError("");
    } catch (e) { setError(e instanceof Error ? e.message : "映射清单无效"); }
  };
  const quit = () => { version.current++; close(); };
  return <Modal title="从本地表头批量编排工作表" open width={1040} onCancel={quit}
    footer={<><Button onClick={quit}>取消导入</Button><Button type="primary" disabled={stale || busy || !token || review.pending}
      onClick={()=>{ if (token) void review.run("verify",token).then(result=>{if (result) apply(candidates,token);}); }}>应用已确认的 {selected.length} 张表至草稿</Button></>}>
    <p>文件不上传。仅提取可见页的指定表头行、文字和物理列位置；忽略隐藏内容、公式、合并标题和非文本单元格。</p>
    <input type="file" aria-label="选择表头工作簿" accept=".xlsx" disabled={busy || stale}
      onChange={event=>{ const file=event.currentTarget.files?.[0]; event.currentTarget.value=""; if (file) void openFile(file); }} />
    {error && <p role="alert">{error}</p>}
    {stale && <p role="alert">台账草稿或保存状态已变化，请关闭后重新打开。</p>}
    {book && <>
      <details><summary>导入显式映射清单（可选 JSON，不含数据）</summary>
        <p>例如：{JSON.stringify([{sheet:"月度表",headerRow:3,metric:"sales",rows:"items",range:"all",
          columns:{A:{key:"month"},D:{skip:"尚无有效分母"}}}])}</p>
        <Input.TextArea aria-label="无数据映射清单" value={paste} onChange={e=>setPaste(e.target.value)} autoSize={{minRows:2,maxRows:5}}/>
        <Button disabled={!paste.trim() || busy || stale} onClick={importMappings}>载入映射草案</Button>
      </details>
      <div className="ledger-actions">
        <Button disabled={busy || stale} onClick={()=>void read(true)}>读取所有已选表头行</Button>
        <Button disabled={busy || stale} onClick={()=>{
          const valid=new Set(plan.filter(row=>!row.errors.length).map(row=>row.sheet));
          setMappings(old=>new Map([...old].map(([name,item])=>[name,{...item,confirmed:valid.has(name)}])));
        }}>确认所有已完整映射的表</Button>
      </div>
      {busy && <p role="status">正在此浏览器读取表头…</p>}
      <div className="ledger-header-workspace">
        <div className="ledger-header-list" role="navigation" aria-label="工作簿页签">
          {plan.map(row=><Button key={row.sheet} type={row.sheet===current?"primary":"text"}
            aria-pressed={row.sheet===current} onClick={()=>select(row.sheet)}>
              {row.sheet} · {row.errors.length ? "待核对" : row.selected ? "已确认" : "可确认"}
          </Button>)}
        </div>
        <div>
          <h3>{current}</h3>
          <div className="ledger-actions">
            <InputNumber min={1} max={30} precision={0} aria-label="表头行号" value={map.headerRow ?? 1}
              onChange={row=>{ if (row) patch({headerRow:row, columns:{}}); }}/>
            <Button disabled={busy || stale} onClick={()=>void read(false)}>读取此表头行</Button>
            <Select aria-label="目标工作表" value={map.replaceLedger ? `existing:${map.replaceLedger}` : "new"}
              disabled={busy || stale}
              options={[{value:"new",label:"新建工作表"},...replacements.map(item=>({value:`existing:${item.ledger.key}`,
                label:`替换「${item.name}」的列${item.reason ? `（${item.reason}）` : ""}`,disabled:!!item.reason}))]}
              onChange={value=>patch({replaceLedger:value==="new" ? undefined : value.slice("existing:".length),
                target:undefined,metric:undefined,rows:undefined,range:undefined,filter:undefined,columns:{}})}/>
            {!map.replaceLedger && <Input aria-label="新工作表名称" value={map.target ?? current} onChange={e=>patch({target:e.target.value})}/>}
            <Select aria-label="来源指标" disabled={!!map.replaceLedger} value={metric} showSearch optionFilterProp="label"
              options={Object.entries(definitions).map(([value,def])=>({value,label:String(def.title ?? value)}))}
              onChange={metric=>patch({metric,rows:undefined,columns:{},filter:undefined})}/>
            <Select aria-label="原始结果集" disabled={!!map.replaceLedger} value={rows} options={[...options.keys()].map(value=>({value,label:value}))}
              onChange={rows=>patch({rows,columns:{},filter:undefined})}/>
            {!map.replaceLedger && <Checkbox checked={map.range==="all"} onChange={e=>patch({range:e.target.checked?"all":500})}>全部返回行</Checkbox>}
          </div>
          {!!map.replaceLedger && <p>只换列。原表键、页签位置、指标、行集、筛选与导出范围保留。原列键可作为候选，能否写入以取数预检为准。</p>}
          {map.filter !== undefined && <p>保留映射清单中的显式筛选；可在新增工作表后复核。</p>}
          {headings?.cells.map(cell=>{
            const mapping = map.columns?.[cell.position] ?? {};
            return <div key={cell.position} className="ledger-header-column">
              <strong>{cell.position} · {cell.label}</strong>
              <Select aria-label={`映射列 ${cell.position}`} allowClear showSearch value={mapping.key}
                options={keys.map(value=>({value,label:value}))}
                onChange={key=>patchColumn(cell.position,{...mapping,key,skip:undefined})}/>
              <Input aria-label={`单位 ${cell.position}`} value={mapping.unit ?? ""} placeholder="单位（可选）"
                onChange={e=>patchColumn(cell.position,{...mapping,unit:e.target.value})}/>
              <Input aria-label={`跳过原因 ${cell.position}`} value={mapping.skip ?? ""} placeholder="不导出的原因"
                onChange={e=>patchColumn(cell.position,{...mapping,key:undefined,skip:e.target.value})}/>
            </div>;
          })}
          {!!state?.errors.length && <ul aria-label="当前表待核对">{state.errors.map((reason,i)=><li key={i}>{reason}</li>)}</ul>}
          {!!state?.gaps.length && <ul aria-label="明确不导出的列">{state.gaps.map(reason=><li key={reason}>{reason}</li>)}</ul>}
          <Checkbox checked={map.confirmed === true} disabled={busy || stale || !!state?.errors.length && !map.confirmed}
            onChange={e=>patch({confirmed:e.target.checked})}>{map.replaceLedger ? "确认替换这张表的列" : "确认新增这张表"}</Checkbox>
        </div>
      </div>
      <details open><summary>预览已确认的新增与替换</summary>
        <p>新表按本地页签顺序追加；替换保留现有表的位置。未确认 {plan.length-selected.length} 张不保存。</p>
        <ol>{selected.map(row=><li key={row.sheet}>{row.previous ? "替换" : "新增"}「{row.target}」：{row.errors.length ? row.errors[0]
          : `${row.ledger?.metric} / ${row.ledger?.sheets[0].rows} · ${row.ledger?.sheets[0].columns.length} 列`}
          {row.previous && row.ledger && <div aria-label={`「${row.target}」的列差异`}>
            <div>原列：{row.previous.sheets[0].columns.map(c=>`${c.label} [${c.key}]`).join(" → ")}</div>
            <div>新列：{row.ledger.sheets[0].columns.map(c=>`${c.label} [${c.key}]`).join(" → ")}</div>
          </div>}
        </li>)}</ol>
      </details>
      {selected.length > 0 && <LedgerHeaderReviewPanel review={review} disabled={stale || busy || !ready}/>}
    </>}
  </Modal>;
}
