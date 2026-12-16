import { useEffect, useRef, useState } from "react";
import { Alert, Button, Checkbox, Modal, Space, Spin, Typography } from "antd";
import { humanError } from "../api";
import type { components } from "../api-types.gen";
import "./ReportReviewDialog.css";

type Draft = components["schemas"]["ReportReview"];
type Summary = components["schemas"]["ReadingSummary"];
const base = "/api/report-reviews";

async function read<T>(path = "", init?: RequestInit): Promise<T> {
  const response = await fetch(base + path, init);
  if (!response.ok) throw new Error(await response.text());
  return response.json();
}

export default function ReportReviewDialog({close}: {close: () => void}) {
  const [draft, setDraft] = useState<Draft>();
  const [list, setList] = useState<Summary[]>([]);
  const [file, setFile] = useState<File>();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [preview, setPreview] = useState(false);
  const [current, setCurrent] = useState(0);
  const material = useRef<HTMLInputElement>(null);
  const source = useRef<HTMLDivElement>(null);

  useEffect(() => {
    if (!draft) read<Summary[]>().then(setList).catch(e => setError(humanError(e)));
  }, [draft]);

  async function load(path: string, init?: RequestInit) {
    setBusy(true);
    setError("");
    try {
      setDraft(await read<Draft>(path, init));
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

  function toggle(index: number) {
    if (!draft) return;
    const next = new Set(draft.confirmed);
    if (next.has(index)) next.delete(index); else next.add(index);
    void load("/" + draft.id + "/confirmed", {
      method: "PUT", headers: {"Content-Type":"application/json"}, body: JSON.stringify([...next]),
    });
  }

  function locate(index: number) {
    setCurrent(index);
    source.current?.children[index]?.scrollIntoView({block:"nearest"});
  }

  return <Modal open title={draft ? "核对草稿 · " + draft.name : "从已有报告创建"}
    width={draft ? 1080 : 600} onCancel={close} closable={!busy} keyboard={!busy}
    mask={{closable:false}} footer={<Space wrap>
      {draft && <Button disabled={busy} onClick={() => {
        setDraft(undefined); setCurrent(0); setPreview(false); setError("");
      }}>返回材料</Button>}
      <Button disabled={busy} onClick={close}>{draft ? "关闭" : "取消"}</Button>
      {draft ? <Button type="primary" disabled={busy || !draft.confirmed.length}
        onClick={() => setPreview(!preview)}>{preview ? "继续核对" : "预览已确认内容"}</Button>
        : <Button type="primary" loading={busy} disabled={!file} onClick={recognize}>开始识别</Button>}
    </Space>}>
    {error && <Alert type="error" title={error} showIcon/>}
    {!draft ? <>
      <p>选择一份 DOCX、Markdown 或 HTML（最多 10 MB）。只用成稿也能开始，原件和核对草稿单独保存在本地，不会修改已有方案。</p>
      <input type="file" aria-label="选择历史报告" accept=".docx,.md,.markdown,.html,.htm"
        disabled={busy} onChange={e => {setError("");setFile(e.target.files?.[0]);}} />
      {file && list.some(item => item.name === file.name) && <p>已有同名材料，将另建草稿，不覆盖原件</p>}
      {list.length > 0 && <><h4>继续核对</h4><div className="reading-list">
        {list.map(item => <Button key={item.id} type="text" block disabled={busy}
          onClick={() => load("/" + item.id)}>
          <Typography.Text ellipsis>{item.name}</Typography.Text>
          <small>{new Date(item.created).toLocaleString()} · {item.digest.slice(0,8)}</small>
        </Button>)}
      </div></>}
    </> : <>
      <p>仅核对原文，不代表统计已核实。补充材料仅随草稿保存，不会自动导入或核算。</p>
      <Space wrap>
        <Button disabled={busy} onClick={() => material.current?.click()}>补充同期数据或原图</Button>
        <input type="file" hidden ref={material} accept=".csv,.xlsx,.zip,.png,.jpg,.jpeg" onChange={e => {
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
        <div className={"reading-grid" + (preview ? " reading-preview" : "")}>
          <section hidden={preview}><h4>历史原文 · 只读摘录</h4>
            <div ref={source}>{draft.blocks.map((b,i) =>
              <article key={i} className={current === i ? "reading-current" : ""}>
                <small>{b.position}</small>
                {b.image && <img src={b.image} alt={b.original} loading="lazy"/>}
                {b.original}
              </article>)}</div>
          </section>
          <section><h4>{preview ? "已确认内容 · 统计未核实" : "识别内容"}</h4>
            <div key={String(preview)}>{draft.blocks.map((b,i) => preview && !draft.confirmed.includes(i) ? null :
              <article key={i}>
                {!preview && <Space wrap>
                  <Checkbox disabled={!!b.note || busy} checked={draft.confirmed.includes(i)}
                    onChange={() => toggle(i)}>确认{b.kind}</Checkbox>
                  <Button size="small" type="link" onClick={() => locate(i)}>{b.position}</Button>
                </Space>}
                {b.image && <img src={b.image} alt={b.text} loading="lazy"/>}
                {b.rows.length ? <div className="reading-table"><table><tbody>{b.rows.map((row,j) =>
                  <tr key={j}>{row.map((v,k) => <td key={k}>{v}</td>)}</tr>)}</tbody></table></div>
                  : b.level ? <strong style={{fontSize: Math.max(15,21-b.level*2)}}>{b.text}</strong> : <div>{b.text}</div>}
                {b.note && <div className="reading-note">{b.note}</div>}
              </article>)}</div>
          </section>
        </div>
      </Spin>
    </>}
  </Modal>;
}
