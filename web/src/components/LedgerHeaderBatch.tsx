import { useEffect, useRef, useState } from "react";
import { Button, Checkbox, Input, InputNumber, Modal, Select } from "antd";
import type { Ledger } from "../api";
import type { FieldChoices } from "../ledgerFieldChoices";
import { rowLabelFor } from "../ledgerLabels";
import type { HeaderCell, HeaderSource } from "../ledgerHeaderWorkbook";
import { LedgerHeaderReviewPanel, useHeaderReview, type HeaderDeadline } from "./LedgerHeaderReview";
import {
  applyHeaderLedgers, headerFieldChoices, headerMatchFields, headerReplacementFields, headerReplacementTargets, headerSuggestion,
  isHeaderDirectory, parseHeaderMappings, planHeaderLedgers, type HeaderMapping, type HeaderSelection,
} from "../ledgerHeaderPlan";

const STEPS = ["选择本地样表", "匹配字段", "预览并应用"] as const;
const labelMatches = (text:string, query:string) => text.toLocaleLowerCase().includes(query.trim().toLocaleLowerCase());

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
  const [step, setStep] = useState(0);
  const [book, setBook] = useState<HeaderSource>();
  const [fileName, setFileName] = useState("");
  const [heads, setHeads] = useState(new Map<string,HeaderSelection>());
  const [mappings, setMappings] = useState(new Map<string,HeaderMapping>());
  const [current, select] = useState("");
  const [sheetFilter, filterSheets] = useState("");
  const [columnFilter, filterColumns] = useState("");
  const [paste, setPaste] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const version = useRef(0);
  const heading = useRef<HTMLHeadingElement>(null);
  useEffect(()=>{ heading.current?.focus(); },[step]);

  const names = (book?.sheets ?? []).filter(name=>!isHeaderDirectory(name));
  const directories = (book?.sheets ?? []).filter(isHeaderDirectory);
  const map = mappings.get(current) ?? {sheet:current};
  const headings = heads.get(current);
  const replacements = headerReplacementTargets(drafts,protectedNames,savedKeys);
  const original = replacements.find(item=>item.ledger.key===map.replaceLedger)?.ledger;
  const metric = original?.metric ?? map.metric;
  const rows = original?.sheets[0]?.rows ?? map.rows;
  const forMetric = (id:string) => headerFieldChoices(fields(id),definitions[id]);
  const choices = forMetric(metric ?? "");
  const keys = headerReplacementFields(choices.groups.get(rows ?? ""),original?.sheets[0]) ?? [];
  const columnsFromSameSource = original?.sheets[0]?.columns ??
    drafts.filter(x=>x.metric===metric).flatMap(x=>x.sheets.filter(s=>s.rows===rows).flatMap(s=>s.columns));
  const possible = headerMatchFields(keys, definitions[metric ?? ""],columnsFromSameSource);
  const plan = planHeaderLedgers(names, heads, mappings, drafts, protectedNames, definitions, forMetric, savedKeys);
  const state = plan.find(row=>row.sheet===current);
  const selected = plan.filter(row=>row.selected);
  const ready = selected.length > 0 && selected.every(row=>!!row.ledger);
  const intentionallyChanged = new Set(selected.map(row=>row.ledger?.key));
  const candidates = ready ? applyHeaderLedgers(drafts,selected.map(row=>row.ledger!))
    .filter(item=>intentionallyChanged.has(item.key)) : [];
  const review = useHeaderReview(scope, step===2 && ready ? toConfig(candidates) : undefined,
    JSON.stringify(selected.map(row=>[row.sheet,mappings.get(row.sheet)])));
  const token = review.visible?.headerReviewToken;
  const patch = (change:Partial<HeaderMapping>) => setMappings(prior => new Map(prior).set(current,
    {...prior.get(current), sheet:current, confirmed:false, ...change}));
  const patchColumn = (position:string, item:NonNullable<HeaderMapping["columns"]>[string]) =>
    patch({columns:{...map.columns, [position]:item}});
  const chooseSheet = (name:string) => { select(name); filterColumns(""); };
  async function openFile(file:File) {
    const stamp = ++version.current;
    review.cancel();
    setBusy(true); setError(""); setFileName(""); setBook(undefined); setMappings(new Map()); setHeads(new Map());
    filterSheets(""); filterColumns(""); setPaste("");
    try {
      const {readHeaderWorkbook} = await import("../ledgerHeaderWorkbook");
      const parsed = await readHeaderWorkbook(file);
      if (stamp !== version.current) return;
      setBook(parsed); setFileName(file.name); chooseSheet(parsed.sheets.find(name=>!isHeaderDirectory(name)) ?? "");
    } catch (e) { if (stamp === version.current) setError(e instanceof Error ? e.message : "无法读取工作簿"); }
    finally { if (stamp === version.current) setBusy(false); }
  }
  async function read(all:boolean) {
    if (!book || busy || !current) return;
    setBusy(true); setError("");
    const stamp = version.current;
    const next = new Map(heads);
    try {
      for (const name of all ? names : [current]) {
        const row = mappings.get(name)?.headerRow ?? 1;
        try { next.set(name,{row,cells:await book.header(name,row)}); }
        catch (e) { next.set(name,{row,cells:[],error:e instanceof Error ? e.message : "不能读取表头"}); }
        if (stamp !== version.current) return;
      }
      setHeads(next);
    } finally { if (stamp === version.current) setBusy(false); }
  }
  const importMappings = () => {
    try {
      const parsed = parseHeaderMappings(paste,names);
      setMappings(old=>new Map([...old, ...parsed.map(item => [item.sheet,item] as const)])); setError("");
    } catch (e) { setError(e instanceof Error ? e.message : "映射清单无效"); }
  };
  const move = (next:number) => { version.current++; review.cancel(); setBusy(false); setError(""); setStep(next); };
  const quit = () => { version.current++; review.cancel(); close(); };
  const assign = (cell:HeaderCell, key?:string) => patchColumn(cell.position,
    {...map.columns?.[cell.position],key,skip:undefined});
  const confirm = async () => {
    if (!token) return;
    const stamp = version.current;
    const result = await review.run("verify",token);
    if (result && stamp===version.current) apply(candidates,token);
  };
  const shownSheets = plan.filter(row=>labelMatches(row.sheet,sheetFilter));
  const shownColumns = (headings?.row === (map.headerRow ?? 1) ? headings?.cells : [])?.filter(cell=>
    labelMatches(cell.label+" "+cell.position,columnFilter)) ?? [];
  return <Modal title="按样表配置输出" open width={1160} onCancel={quit}
    afterOpenChange={opened=>{ if (opened) heading.current?.focus(); }}
    footer={<div className="ledger-header-footer">
      <Button onClick={quit}>取消导入</Button>
      {step>0 && <Button onClick={()=>move(step-1)}>上一步</Button>}
      {step===0 && <Button type="primary" disabled={!names.length || busy || stale} onClick={()=>{
        move(1);
      }}>下一步：匹配字段</Button>}
      {step===1 && <Button type="primary" disabled={!ready || busy || stale} onClick={()=>move(2)}>下一步：预览变更（{selected.length} 张）</Button>}
      {step===2 && <Button type="primary" disabled={stale || !token || review.pending}
        onClick={()=>void confirm()}>应用已确认的 {selected.length} 张表至草稿</Button>}
    </div>}>
    <div className="ledger-header-wizard" onKeyDownCapture={event=>{
      if (event.key!=="Escape" || (event.target instanceof Element &&
          event.target.closest('[role="combobox"][aria-expanded="true"]'))) return;
      // A picker gets the first Escape while open. A closed picker must not
      // swallow the dialog's Escape and trap a keyboard user in the wizard.
      event.preventDefault();
      event.stopPropagation();
      quit();
    }}>
      <ol className="ledger-header-steps" aria-label="样表编排步骤">
        {STEPS.map((name,i)=><li key={name} aria-current={i===step?"step":undefined}>{i+1}. {name}</li>)}
      </ol>
      <h3 ref={heading} tabIndex={-1} className="ledger-header-step-heading">{STEPS[step]}</h3>
      {error && <p role="alert">{error}</p>}
      {stale && <p role="alert">台账草稿或保存状态已变化，请关闭后重新打开。</p>}
      {busy && <p role="status">正在此浏览器读取工作簿结构…</p>}
      {step===0 && <>
        <p>这一步只设计出表，不导入业务数据，也不导入整个旧方案。已有方案可直接预览或生成报告。</p>
        <label className="ledger-header-file">选择表头工作簿（.xlsx，最大 8 MB）
          <input type="file" accept=".xlsx" disabled={busy || stale}
            onChange={event=>{ const file=event.currentTarget.files?.[0]; event.currentTarget.value=""; if (file) void openFile(file); }}/>
        </label>
        <p>文件不上传。这里只取可见页的指定表头行、文字和物理列位置；忽略隐藏内容、公式、合并标题和非文本单元格。</p>
        {book && <p role="status">已选「{fileName}」：{names.length} 张可编排工作表。
          {directories.length>0 && <>忽略系统目录：{directories.join("、")}。目录由方案另行生成，不需要映射字段。</>}
          {!names.length && <>这个文件没有可编排的数据页，请另选一个工作簿。</>}
        </p>}
      </>}
      {step===1 && <>
        <div className="ledger-header-tools">
          <Button disabled={busy || stale} onClick={()=>void read(true)}>读取数据页表头</Button>
          <Button disabled={busy || stale} onClick={()=>{
            const valid=new Set(plan.filter(row=>!row.errors.length).map(row=>row.sheet));
            setMappings(old=>new Map([...old].map(([name,item])=>[name,{...item,confirmed:valid.has(name)}])));
          }}>确认所有已完整映射的表</Button>
          <span>已确认 {selected.length} / {names.length} 张{directories.length ? `，另忽略 ${directories.length} 张系统目录` : ""}</span>
        </div>
        <div className="ledger-header-workspace">
          <nav className="ledger-header-list" aria-label="工作簿页签">
            <label>搜索工作表<Input value={sheetFilter} onChange={e=>filterSheets(e.target.value)} allowClear/></label>
            <div className="ledger-header-tabs">{shownSheets.map(row=><Button key={row.sheet} type={row.sheet===current?"primary":"text"}
              aria-pressed={row.sheet===current} onClick={()=>chooseSheet(row.sheet)}>
                {row.sheet} · {row.errors.length ? "待核对" : row.selected ? "已确认" : "可确认"}
            </Button>)}
            {!shownSheets.length && <p>没有符合搜索的工作表。</p>}</div>
          </nav>
          <div className="ledger-header-editor">
            <h4>{current}</h4>
            <div className="ledger-header-source">
              <div><label htmlFor="header-line">表头行号</label>
                <InputNumber id="header-line" min={1} max={30} precision={0} value={map.headerRow ?? 1}
                  onChange={row=>{ if (row) patch({headerRow:row, columns:{}}); }}/></div>
              <Button disabled={busy || stale} onClick={()=>void read(false)}>读取此表头行</Button>
              <div><label htmlFor="header-target">目标工作表</label>
                <Select id="header-target" value={map.replaceLedger ? `existing:${map.replaceLedger}` : "new"}
                  disabled={busy || stale}
                  options={[{value:"new",label:"新建工作表"},...replacements.map(item=>({value:`existing:${item.ledger.key}`,
                    label:`替换「${item.name}」的列${item.reason ? `（${item.reason}）` : ""}`,disabled:!!item.reason}))]}
                  onChange={value=>patch({replaceLedger:value==="new" ? undefined : value.slice("existing:".length),
                    target:undefined,metric:undefined,rows:undefined,range:undefined,filter:undefined,columns:{}})}/></div>
              {!map.replaceLedger && <label>新工作表名称<Input value={map.target ?? current} onChange={e=>patch({target:e.target.value})}/></label>}
              <div><label htmlFor="header-metric">来源指标</label>
                <Select id="header-metric" disabled={!!map.replaceLedger} value={metric} showSearch optionFilterProp="label"
                  options={Object.entries(definitions).map(([value,def])=>({value,label:def.title ? `${def.title} [${value}]` : value}))}
                  onChange={metric=>patch({metric,rows:undefined,columns:{},filter:undefined})}/></div>
              <div><label htmlFor="header-rows">结果集</label>
                <Select id="header-rows" disabled={!!map.replaceLedger || !metric} value={rows} showSearch optionFilterProp="label"
                  options={[...choices.groups.keys()].map(value=>({value,label:rowLabelFor(value)===value?value:`${rowLabelFor(value)} [${value}]`}))}
                  onChange={rows=>patch({rows,columns:{},filter:undefined})}/></div>
              {!map.replaceLedger && <Checkbox checked={map.range==="all"} onChange={e=>patch({range:e.target.checked?"all":500})}>全部返回行</Checkbox>}
            </div>
            {metric && !choices.groups.size && !map.replaceLedger && <p>没有可核实的结果集。请先获取指标的真实结果，再回来添加列。</p>}
            {!!map.replaceLedger && <p>只换列，保留原表位置、指标、行集、筛选和导出范围。</p>}
            {map.filter !== undefined && <p>保留映射清单中的显式筛选。</p>}
            <div className="ledger-header-tools">
              <label>搜索表头或列位置<Input value={columnFilter} onChange={e=>filterColumns(e.target.value)} allowClear/></label>
              {rows && <span>{choices.origins.get(rows)==="observed"?"字段依据：当前真实结果":"字段依据：声明或原配置，待取数核对"}</span>}
            </div>
            {shownColumns.map(cell=>{
              const mapping = map.columns?.[cell.position] ?? {};
              const hint=headerSuggestion(cell,headings?.cells ?? [],possible);
              const id=`header-map-${cell.position}`;
              return <div key={cell.position} className="ledger-header-column">
                <div className="ledger-header-cellname"><strong>{cell.position} · {cell.label}</strong>
                  {hint.reason==="ambiguous" && <span>同名或多候选，按列位置分别确认</span>}
                  {hint.reason==="semantic" && <span>候选：{hint.candidates[0].label}，请核对分母、单位或统计粒度</span>}
                  {hint.reason==="unique" && !mapping.key && !mapping.skip && <Button size="small" onClick={()=>{ document.getElementById(id)?.focus(); assign(cell,hint.candidates[0].key); }}>
                    选用建议：{hint.candidates[0].label}</Button>}
                </div>
                <div><label htmlFor={id}>映射列 {cell.position}</label>
                  <Select id={id} allowClear showSearch optionFilterProp="label" disabled={!rows} value={mapping.key}
                    options={possible.map(({key,label,unit})=>({value:key,label:`${label}${label!==key?` [${key}]`:""}${unit?` · ${unit}`:""}`}))}
                    onChange={key=>assign(cell,key)}/></div>
                <label>单位 {cell.position}<Input value={mapping.unit ?? ""} placeholder="可选"
                  onChange={e=>patchColumn(cell.position,{...mapping,unit:e.target.value})}/></label>
                <label>跳过原因 {cell.position}<Input value={mapping.skip ?? ""} placeholder="不导出这一列"
                  onChange={e=>patchColumn(cell.position,{...mapping,key:undefined,skip:e.target.value})}/></label>
              </div>;
            })}
            {columnFilter && !shownColumns.length && <p>没有符合搜索的列。</p>}
            {!!state?.errors.length && <details><summary>当前表有 {state.errors.length} 项待核对</summary>
              <ul aria-label="当前表待核对">{state.errors.map((reason,i)=><li key={i}>{reason}</li>)}</ul></details>}
            {!!state?.gaps.length && <ul aria-label="明确不导出的列">{state.gaps.map(reason=><li key={reason}>{reason}</li>)}</ul>}
            <Checkbox checked={map.confirmed === true} disabled={busy || stale || !!state?.errors.length && !map.confirmed}
              onChange={e=>patch({confirmed:e.target.checked})}>{map.replaceLedger ? "确认替换这张表的列" : "确认新增这张表"}</Checkbox>
          </div>
        </div>
        <details className="ledger-header-advanced"><summary>高级选项：导入无数据的 JSON 映射</summary>
          <p>载入映射后仍须核对并确认。列使用 Excel 位置字母，不输入样本值。</p>
          <Input.TextArea aria-label="无数据映射清单" value={paste} onChange={e=>setPaste(e.target.value)} autoSize={{minRows:2,maxRows:5}}/>
          <Button disabled={!paste.trim() || busy || stale} onClick={importMappings}>载入映射草案</Button>
        </details>
      </>}
      {step===2 && <>
        <p role="status">新增 {selected.filter(row=>!row.previous).length} 张，替换 {selected.filter(row=>!!row.previous).length} 张，
          不改 {plan.length-selected.length} 张，系统目录 {directories.length} 张不导入。应用只修改草稿，仍须另行保存。</p>
        <div className="ledger-header-review-list">
          {selected.map(row=><details key={row.sheet} open={selected.length===1}>
            <summary>{row.previous ? "替换" : "新增"}「{row.target}」 · {row.ledger?.metric} / {row.ledger?.sheets[0].rows}</summary>
            {row.previous && <p>原列：{row.previous.sheets[0].columns.map(c=>`${c.label} [${c.key}]`).join(" → ")}</p>}
            <table><thead><tr><th>原表位置</th><th>输出表头</th><th>结果字段</th></tr></thead>
              <tbody>{heads.get(row.sheet)?.cells.flatMap(cell=>{
                const field=mappings.get(row.sheet)?.columns?.[cell.position];
                return field?.key ? [<tr key={cell.position}><td>{cell.position}</td><td>{cell.label}</td><td>{field.key}</td></tr>] : [];
              })}</tbody></table>
            {!!row.gaps.length && <p>不导出的列：{row.gaps.join("；")}</p>}
          </details>)}
          {plan.some(row=>!row.selected) && <details><summary>查看不修改的工作表</summary>
            <ul>{plan.filter(row=>!row.selected).map(row=><li key={row.sheet}>{row.sheet}：未确认{row.errors.length ? `（${row.errors[0]}）` : ""}</li>)}</ul>
          </details>}
        </div>
        {!!selected.length && <LedgerHeaderReviewPanel review={review} disabled={stale || !ready}/>}
      </>}
    </div>
  </Modal>;
}
