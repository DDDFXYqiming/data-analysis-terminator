import { lazy, Suspense, useEffect, useRef, useState } from "react";
import { Alert, Button, Modal, Space, Spin, Typography } from "antd";
import { humanError } from "../api";
import type { components } from "../api-types.gen";
import "./ReportReviewDialog.css";
import ReadingHandoff from "./ReadingHandoff";
import ReadingStores from "./ReadingStores";
import ReadingTrial from "./ReadingTrial";
import ReadingAdvice from "./ReadingAdvice";
import ReadingFragments from "./ReadingFragments";
import ReadingPeriods from "./ReadingPeriods";
import ReadingWorkspace from "./ReadingWorkspace";
import ReadingArchiveOriginal from "./ReadingArchiveOriginal";
import ReadingArchiveImpact, { type ArchiveImpactItem } from "./ReadingArchiveImpact";

const ReadingTrend = lazy(() => import("./ReadingTrend"));

type Draft = components["schemas"]["ReportReview"];
type Decision = components["schemas"]["DecisionEdit"];
type Summary = components["schemas"]["ReadingSummary"];
const base = "/api/report-reviews";

async function read<T>(path = "", init?: RequestInit): Promise<T> {
  const response = await fetch(base + path, init);
  if (!response.ok) throw new Error(await response.text());
  return response.json();
}

export default function ReportReviewDialog({close,openProfile,initialDraft}: {close: () => void;openProfile:(name:string)=>void;initialDraft?:Draft}) {
  const [draft, setDraft] = useState<Draft | undefined>(initialDraft);
  const [list, setList] = useState<Summary[]>([]);
  const [file, setFile] = useState<File>();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [handoff,setHandoff] = useState(false);
  const [trend,setTrend] = useState(false);
  const [stores,setStores] = useState(false);
  const [trial,setTrial] = useState(false);
  const [advice,setAdvice] = useState(false);
  const [fragments,setFragments] = useState(false);
  const [periods,setPeriods] = useState(Boolean(initialDraft?.archive));
  const [preview, setPreview] = useState(false);
  const [impact,setImpact] = useState(false);
  const [showChecks,setShowChecks] = useState(false);
  const [returnTo,setReturnTo] = useState<"impact"|"handoff">();
  const [impactTarget,setImpactTarget] = useState<ArchiveImpactItem>();
  const [archiveOpen,setArchiveOpen] = useState(false);
  const [notes, setNotes] = useState<Record<number,string>>({});
  const [conflict,setConflict] = useState<{index:number;edit:Decision;stale:boolean}>();

  const material = useRef<HTMLInputElement>(null);


  useEffect(() => {
    read<Summary[]>().then(setList).catch(e => setError(humanError(e)));
  }, []);

  async function load(path: string, init?: RequestInit) {
    setBusy(true);
    setError("");
    try {
      const fresh = await read<Draft>(path, init);
      setDraft(fresh);
      setList(items => items.some(i => i.id === fresh.id) ? items : [fresh,...items]);
      setFile(undefined);
    } catch (e) { setError(humanError(e)); }
    finally { setBusy(false); }
  }

  function recognize() {
    if (!file) return;
    const data = new FormData();
    data.append("report", file);
    void load("", {method: "POST", body: data});
  }

  async function decide(index:number,edit:Decision) {
    if (!draft || busy) return;
    setBusy(true);
    setError("");
    try {
      const response = await fetch(base + "/" + draft.id + "/decisions/" + index,{
        method:"PUT",headers:{"Content-Type":"application/json"},body:JSON.stringify(edit),
      });
      if (response.status===409) {
        setConflict({index,edit,stale:true});
        setDraft(await read<Draft>("/"+draft.id));
        setConflict({index,edit,stale:false});
        return;
      }
      if (!response.ok) throw new Error(await response.text());
      setDraft(await response.json());
      setConflict(undefined);
      setNotes(old => Object.fromEntries(Object.entries(old).filter(([i])=>i!==String(index))));
    } catch (e) {setError(humanError(e));}
    finally {setBusy(false);}
  }

  function toggle(index: number) {
    if (!draft || conflict) return;
    const old=draft.decisions[index];
    void decide(index,{status:draft.confirmed.includes(index) ? "pending" : "confirmed",
      revision:draft.revision, month:old?.month || "",note:old?.note || ""});
  }

  function leave(next: () => void) {
    if (!Object.values(notes).some(Boolean) || window.confirm("暂记答案未提交，离开会丢弃这些答案。仍要离开吗？")) {
      setNotes({});
      setConflict(undefined);
      next();
    }
  }

  function inspectImpact(item:ArchiveImpactItem, origin:"impact"|"handoff") {
    setImpact(false);setHandoff(false);setReturnTo(origin);setImpactTarget(item);
    if(item.target==="advice")setAdvice(true);
    if(item.target==="fragments")setFragments(true);
    if(item.target==="trial")setTrial(true);
    if(item.target==="periods")setPeriods(true);
  }
  function finishInspection() {
    setFragments(false);setAdvice(false);setTrial(false);setPeriods(false);
    if(returnTo==="impact")setImpact(true);
    if(returnTo==="handoff"){setShowChecks(true);setHandoff(true);}
    setReturnTo(undefined);setImpactTarget(undefined);
    if(draft)void load("/"+draft.id);
  }

  return <Modal open title={draft ? "核对草稿 · " + draft.name : "从已有报告创建"}
    width={draft ? 1220 : 600} onCancel={() => {if(!impact && !fragments && !advice && !trial && !stores && !trend && !handoff) leave(close);}} closable={!busy && !impact && !fragments && !advice && !trial && !stores && !trend && !handoff} keyboard={!busy && !impact && !fragments && !advice && !trial && !stores && !trend && !handoff}
    mask={{closable:false}} footer={<Space wrap>
      {draft && !impact && !fragments && !advice && !trial && !stores && !trend && !handoff && <Button disabled={busy} onClick={() => leave(() => {
        setDraft(undefined); setFragments(false); setPeriods(false); setPreview(false); setError("");
      })}>返回材料</Button>}
      {!impact && !fragments && !advice && !trial && !stores && !trend && !handoff && <Button disabled={busy} onClick={() => leave(close)}>{draft ? "关闭" : "取消"}</Button>}
      {draft && !impact && !periods && !fragments && !advice && !trial && !stores && !trend && !handoff ? <Button type="primary" disabled={busy || !draft.confirmed.length}
        onClick={() => setPreview(!preview)}>{preview ? "继续核对" : "预览已确认内容"}</Button>
        : !draft && <Button type="primary" loading={busy} disabled={!file} onClick={recognize}>开始识别</Button>}
    </Space>}>
    {error && <Alert type="error" title={error} showIcon/>}
    {draft && conflict && <Alert type="warning" title="另一个窗口已更新此草稿"
      description={<>
        <p>原文位置：{draft.blocks[conflict.index].position}。{conflict.stale ? "读取最新决定失败，请先重开草稿。" :
          "最新决定："+({confirmed:"已确认",pending:"待确认",skipped:"暂时跳过"}[draft.decisions[conflict.index]?.status || "pending"])
          +"；最新备注："+(draft.decisions[conflict.index]?.note || "无")}</p>
        <p>你的决定：{({confirmed:"确认",pending:"待确认",skipped:"暂时跳过"})[conflict.edit.status]}；备注：{conflict.edit.note || "无"}</p>
        <Space wrap>
          <Button onClick={()=>setConflict(undefined)}>保留最新决定</Button>
          <Button disabled={busy || conflict.stale} onClick={()=>decide(conflict.index,{...conflict.edit,revision:draft.revision})}>
            仍应用我的决定
          </Button>
        </Space>
      </>}/>}
    {!draft ? <>
      <p>选择一份 DOCX、Markdown 或 HTML（最多 10 MB）。只用成稿也能开始，原件和核对草稿单独保存在本地，不会修改已有方案。</p>
      <input type="file" aria-label="选择历史报告" accept=".docx,.md,.markdown,.html,.htm"
        disabled={busy} onChange={e => {setError("");setFile(e.target.files?.[0]);}} />
      {file && list.some(item => item.name === file.name) && <p>已有同名材料，将另建草稿，不覆盖原件</p>}
      {list.length > 0 && <><h4>继续核对</h4><div className="reading-list">
        {list.map(item => <Button key={item.id} type="text" block disabled={busy}
          onClick={() => load("/" + item.id)}>
          <Typography.Text ellipsis>{item.name}</Typography.Text>
          <small>{item.archive ? item.archive.month+" → "+item.archive.next_month+" · "+item.archive.name : new Date(item.created).toLocaleString()} · {item.digest.slice(0,8)}</small>
        </Button>)}
      </div></>}
    </> : impact ? <ReadingArchiveImpact draft={draft.id} revision={draft.revision}
    open={item=>inspectImpact(item,"impact")} close={()=>setImpact(false)}/> :
    handoff ? <ReadingHandoff key={draft.id} draft={draft} open={openProfile}
      showChecks={showChecks} inspect={item=>inspectImpact(item,"handoff")} close={() => {setHandoff(false); void load("/"+draft.id);}}/> : trend ? <Suspense fallback={<Spin/>}><ReadingTrend key={draft.id} draft={draft} close={() => {setTrend(false); void load("/"+draft.id);}}/></Suspense> : stores ? <ReadingStores key={draft.id} draft={draft} close={() => {setStores(false); void load("/"+draft.id);}}/> : trial ? <ReadingTrial key={draft.id} draft={draft} close={finishInspection}/> : advice ? <ReadingAdvice key={draft.id} draft={draft} initialSource={impactTarget?.source??undefined} close={finishInspection}/> : fragments ? <ReadingFragments key={draft.id} draft={draft} initialFragment={impactTarget?.fragment} close={finishInspection}/> : <>
      {draft.archive && <p>续做 <strong>{draft.archive.next_month}</strong> · 基于 {draft.archive.profile} 的 {draft.archive.month}
        {" "}归档（{draft.archive.name}，{draft.archive.generated_at.replace("T"," ")} 留存）。旧原件不改写，不自动沿用旧数据。</p>}
      <p>仅核对原文，不代表统计已核实。补充材料仅随草稿保存，不会自动导入或核算。</p>
      <Space wrap>
        {draft.archive && <Button disabled={busy} onClick={() => setArchiveOpen(true)}>回看 {draft.archive.month} 归档原件</Button>}
        <Button disabled={busy} onClick={() => periods&&returnTo ? finishInspection() : setPeriods(!periods)}>{periods ? "返回原文核对" : "按期间配对材料"}</Button>
        {draft.archive&&!periods&&<Button disabled={busy} onClick={()=>setImpact(true)}>本期变化</Button>}
        {!periods && <Button disabled={busy} onClick={() => setFragments(true)}>核对数字与期间</Button>}
        {!periods && <Button disabled={busy} onClick={() => setAdvice(true)}>复核经营建议</Button>}
        {!periods && <Button disabled={busy} onClick={() => setTrial(true)}>试算投诉率口径</Button>}
        {!periods && <Button disabled={busy} onClick={() => setStores(true)}>核对门店排行</Button>}
        {!periods && <Button disabled={busy} onClick={() => setTrend(true)}>核对月度趋势</Button>}
        {!periods && <Button disabled={busy} onClick={() => {setShowChecks(false);setHandoff(true);}}>进入常规编辑器</Button>}
        {!periods && <Button disabled={busy} onClick={() => material.current?.click()}>补充原图</Button>}
        <input type="file" hidden ref={material} accept=".png,.jpg,.jpeg" onChange={e => {
          const chosen = e.target.files?.[0];
          if (!chosen) return;
          const data = new FormData();
          data.append("material", chosen);
          e.target.value = "";
          void load("/" + draft.id + "/materials", {method:"POST",body:data});
        }}/>
        {draft.materials.map(item => <small key={item}>{item}</small>)}
      </Space>
      <p>来源 {draft.digest.slice(0,12)} · 已确认 {draft.confirmed.length} / {draft.blocks.length}
        {" · "}需人工处理 {draft.blocks.filter(b => b.note).length} · {busy ? "正在保存" : "草稿已保存"}</p>
      <Spin spinning={busy}>
        {periods && <ReadingPeriods key={draft.id} draft={draft} reports={list.some(item=>item.id===draft.id) ? list : [draft,...list]} busy={busy} load={load}/>}
        <div hidden={periods}>
        <ReadingWorkspace draft={draft} preview={preview} busy={busy || !!conflict} toggle={toggle} notes={notes} decide={decide}
          update={(index,text) => setNotes(old => ({...old,[index]:text}))}/>
        </div>
      </Spin>
      {archiveOpen && draft.archive && <ReadingArchiveOriginal key={draft.id} draft={draft} close={() => setArchiveOpen(false)}/>}
    </>}
  </Modal>;
}
