import { useEffect, useState } from "react";
import { Alert, Button, InputNumber, Modal } from "antd";
import { auxiliaryEvidence, humanError, type EvidenceFile, type EvidenceInventory, type EvidenceReceipt } from "../api";

type Row = Record<string, unknown>;
type Mapping = Record<string, string>;
const NONE = "";

export function AuxiliaryEvidenceModal({ profile, onClose, onImported }: {
  profile: string; onClose: () => void; onImported: () => void;
}) {
  const [info, setInfo] = useState<EvidenceInventory>();
  const [mode, setMode] = useState("personnel");
  const [title, setTitle] = useState("");
  const [source, setSource] = useState("");
  const [file, setFile] = useState<File>();
  const [header, setHeader] = useState(1);
  const [sourceSheet, setSourceSheet] = useState("");
  const [opened, setOpened] = useState<EvidenceFile>();
  const [mapping, setMapping] = useState<Mapping>({});
  const [manual, setManual] = useState(false);
  const [rows, setRows] = useState<Row[]>([]);
  const [duplicates, setDuplicates] = useState("reject");
  const [confirmed, setConfirmed] = useState(false);
  const [completeReceipts, setCompleteReceipts] = useState(false);
  const [receipt, setReceipt] = useState<EvidenceReceipt>();
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [busy, setBusy] = useState(false);
  const clearPreview = () => { setReceipt(undefined); setError(""); setNotice(""); };
  useEffect(() => {
    let live = true;
    auxiliaryEvidence.list(profile).then(data => { if(live) setInfo(data); })
      .catch(e => { if(live) setError(humanError(e)); });
    return () => { live = false };
  }, [profile]);
  const schema = info?.schemas[mode];
  const required = [...(schema?.keys ?? []), ...(schema?.required ?? [])];
  const latest = (info?.sources ?? []).filter((item, index, all) =>
    all.findIndex(x => x.id === item.id) === index);
  const previous = latest.find(item => item.id === source);
  const effective = manual ? Object.fromEntries([...new Set([...required, ...Object.keys(mapping)])].map(k => [k,k])) : mapping;
  const ready = !!schema && !!title.trim() && confirmed && required.every(k => !!effective[k]) &&
    (manual || !!file && !!opened) && new Set(Object.values(effective)).size === Object.keys(effective).length;

  async function handle(fn: () => Promise<void>) {
    if (busy) return;
    setBusy(true); setError("");
    try { await fn(); } catch (e) { setError(humanError(e)); }
    finally { setBusy(false); }
  }
  const useSource = (id: string) => {
    setSource(id); setRows([]); setMapping({}); setCompleteReceipts(false); clearPreview();
    const found = latest.find(item => item.id === id);
    if (found) { setTitle(found.title); setMode(found.mode); }
  };

  const read = async (sheet = sourceSheet) => {
    if (!file) return;
    await handle(async () => {
      const data = await auxiliaryEvidence.headers(profile, file, sheet, header);
      setOpened(data); setSourceSheet(data.sheet); setMapping({}); clearPreview();
    });
  };
  const save = async (publish: boolean) => {
    if (!ready || publish && !receipt) return;
    await handle(async () => {
      const response = await auxiliaryEvidence.version(profile,
        {mode, title, source: source || null, expected: previous?.version ?? 0, duplicate: duplicates,
          mapping: effective, confirmed, header_row:header, sheet:sourceSheet,
          complete_receipts: mode === "feedback" && completeReceipts,
          manual: manual ? rows.map(row => Object.fromEntries(Object.entries(row).filter(([k]) => k in effective))) : null},
        manual ? undefined : file, publish ? receipt?.token : undefined);
      if (response.review) setReceipt(response.review);
      if (response.saved) {
        setNotice(`已保存 ${response.saved.title} v${response.saved.version}，不修改主数据和之前生成的文件`);
        setSource(response.saved.id); setReceipt(undefined);
        setInfo(await auxiliaryEvidence.list(profile));
        onImported();
      }
    });
  };
  return <Modal open title="同方案辅助资料" footer={null} width={690} onCancel={onClose}>
    {error && <Alert type="error" showIcon message={error}/>}
    {notice && <Alert type="success" showIcon message={notice}/>}
    {!info && !error && <p>读取本方案的资料版本…</p>}
    {info && <fieldset disabled={busy}>
      <p>只保留点选的脱敏业务值。文件、未选列、个人标识和旧成品不会复制到方案。最多 {info.limit} 行。</p>
      <label>登记或替换 <select aria-label="登记或替换资料" value={source} onChange={e=>useSource(e.target.value)}>
        <option value="">登记新资料</option>{latest.map(item=><option key={item.id} value={item.id}>{item.title} · v{item.version}</option>)}
      </select></label>{" "}
      <label>资料类型 <select aria-label="资料类型" value={mode} disabled={!!source} onChange={e=>{
        setMode(e.target.value); setMapping({}); setRows([]); setCompleteReceipts(false); clearPreview();
      }}>{Object.entries(info.schemas).map(([key, kind])=><option value={key} key={key}>{kind.title}</option>)}</select></label>
      <br/><label>资料名称 <input aria-label="资料名称" maxLength={80} value={title} onChange={e=>{setTitle(e.target.value);clearPreview()}}/></label>
      <p><label><input type="checkbox" checked={manual} onChange={e=>{setManual(e.target.checked);setMapping({});clearPreview()}}/>直接录入小表</label></p>
      {manual ? <>
        {previous && <button type="button" onClick={()=>void handle(async()=>{
          const saved = await auxiliaryEvidence.rows(profile, previous.id, previous.mode, previous.version);
          if (saved.rows.length > 20) throw Error("已有资料超过可手改的 20 行，请上传替换文件");
          setRows(saved.rows);setCompleteReceipts(saved.completeReceipts);
          setMapping(Object.fromEntries(saved.fields.map(key=>[key,key])));clearPreview();
        })}>读取当前版本后维护</button>}
        <div>{Object.entries(schema?.fields ?? {}).filter(([key])=>!required.includes(key)).map(([key,label])=>
          <label key={key} style={{marginInlineEnd:8}}><input type="checkbox" checked={key in mapping} onChange={e=>{
            const next={...mapping};if(e.target.checked)next[key]=key;else delete next[key];setMapping(next);clearPreview();
          }}/>{label}</label>)}</div>
        {rows.map((row,i)=><fieldset key={i}><legend>第 {i+1} 行</legend>
          {Object.keys(effective).map(key=><label key={key} style={{display:"block"}}>{schema?.fields[key]}{" "}
            <input aria-label={`第${i+1}行 ${schema?.fields[key] ?? key}`} value={typeof row[key] === "boolean" ? row[key] ? "是" : "否" : String(row[key]??"")}
              maxLength={400} onChange={e=>{
                setRows(list=>list.map((item,n)=>n===i?{...item,[key]:e.target.value}:item));clearPreview();
              }}/></label>)}
          <button type="button" onClick={()=>{setRows(list=>list.filter((_,n)=>n!==i));clearPreview()}}>移除第 {i+1} 行</button>
        </fieldset>)}
        <button type="button" disabled={rows.length>=20} onClick={()=>{setRows([...rows,{}]);clearPreview()}}>增加资料行</button>
      </> : <>
        <label>选择脱敏工作簿或 CSV <input aria-label="选择脱敏工作簿或 CSV" type="file" accept=".xlsx,.csv"
          onChange={e=>{setFile(e.target.files?.[0]);setOpened(undefined);setSourceSheet("");setMapping({});clearPreview()}}/></label>
        <div><label>表头行 <InputNumber size="small" min={1} max={20} aria-label="资料表头行" value={header}
          onChange={v=>{setHeader(v??1);setOpened(undefined);clearPreview()}}/></label>{" "}
          <Button size="small" disabled={!file} onClick={()=>void read()}>读取资料表头</Button></div>
        {opened && <>
          {opened.sheets.length > 1 && <label>资料工作表 <select aria-label="资料工作表" value={sourceSheet}
            onChange={e=>void read(e.target.value)}>{opened.sheets.map(s=><option key={s}>{s}</option>)}</select></label>}
          {Object.entries(schema?.fields??{}).map(([key,label])=><label key={key} style={{display:"block"}}>
            {label}{required.includes(key)?" *":""}{" "}
            <select aria-label={`映射 ${label}`} value={mapping[key]??NONE} onChange={e=>{
              const next={...mapping};if(e.target.value)next[key]=e.target.value;else delete next[key];setMapping(next);clearPreview();
            }}><option value="">{required.includes(key)?"请选择":"不保留此列"}</option>
              {opened.headers.map(v=><option key={v} disabled={Object.values(mapping).includes(v)&&mapping[key]!==v}>{v}</option>)}
            </select>
          </label>)}
        </>}
      </>}
      <p><label>重复业务键 <select aria-label="重复业务键策略" value={duplicates} onChange={e=>{setDuplicates(e.target.value);clearPreview()}}>
        <option value="reject">发现重复即停止</option><option value="identical">只折叠字段完全相同的行</option>
      </select></label></p>
      {mode==="feedback"&&<p><label><input type="checkbox" checked={completeReceipts}
        onChange={e=>{setCompleteReceipts(e.target.checked);clearPreview()}}/>这是所选账期与授权范围内的完整回执底表，可供对照核验</label>
        {!completeReceipts&&<small>未确认完整时仍可看已收到的回执，但不能用来判断哪个地区缺报</small>}</p>}
      <p><label><input type="checkbox" checked={confirmed} onChange={e=>{setConfirmed(e.target.checked);clearPreview()}}/>确认仅使用这份已脱敏的业务资料，不含个人标识</label></p>
      <Button disabled={!ready||busy} onClick={()=>void save(false)}>预览资料版本</Button>{" "}
      {receipt && <section aria-label="资料替换预览">
        <p>v{receipt.nextVersion} · {receipt.previousRows} → {receipt.rowCount} 行 · 新增 {receipt.newKeys} 个业务键 · 去掉 {receipt.missingKeys} 个旧键
          {receipt.duplicateRows ? ` · 折叠 ${receipt.duplicateRows} 行完全相同的重复值` : ""}</p>
        {mode==="feedback"&&<p>{receipt.completeReceipts?"已确认可用完整回执范围":"完整性未确认，仅展示已收到记录"}</p>}
        <p>旧版本继续保留，供已固定的指标和曾生成的文件追溯</p>
        <Button type="primary" disabled={!ready||busy} onClick={()=>void save(true)}>确认保存资料版本</Button>{" "}
        <Button onClick={()=>setReceipt(undefined)}>取消本次预览</Button>
      </section>}
    </fieldset>}
  </Modal>;
}
