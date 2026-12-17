import { useEffect, useState } from "react";
import { Alert, Button, Modal, Space } from "antd";
import type { components } from "../api-types.gen";

type Draft = components["schemas"]["ReportReview"];
type Status = "loading" | "available" | "missing" | "changed" | "error";
const notes = {
  missing: "档案原始文件现在不可用。下方是开立草稿时留存的同版只读摘录，不是新成品。",
  changed: "档案原始文件已改变。下方只显示此前留存的摘录，不用其他版本替代。",
  error: "暂时无法核实档案文件。下方是草稿留存的摘录，未读取其他成品。",
};

export default function ReadingArchiveOriginal({draft, close}: {draft: Draft; close: () => void}) {
  const [status,setStatus] = useState<Status>("loading");
  const endpoint = "/api/report-reviews/"+encodeURIComponent(draft.id)+"/archive-original";
  useEffect(() => {
    const controller = new AbortController();
    fetch(endpoint, {signal:controller.signal, cache:"no-store"})
      .then(async r => {
        if (!r.ok) throw new Error();
        const value = (await r.json()).status;
        if (!controller.signal.aborted) setStatus(
          value === "available" || value === "changed" || value === "missing" ? value : "error",
        );
      })
      .catch(() => { if (!controller.signal.aborted) setStatus("error"); });
    return () => controller.abort();
  }, [endpoint]);
  const basis = draft.archive;
  if (!basis) return null;
  return <Modal open title={basis.month+" 归档原件 · 只读"} width={850} onCancel={close}
    footer={<Space>
      {status === "available" && <Button href={endpoint+"?download=true"} download={draft.name}>下载同版原件</Button>}
      <Button type="primary" onClick={close}>返回 {basis.next_month} 核对</Button>
    </Space>}>
    <p>{basis.profile} · {basis.name} · {draft.name} · {draft.digest.slice(0,12)}</p>
    {status==="loading" ? <p role="status">正在核实归档原件…</p> :
      status==="available" ? <p>已核对为草稿所依据的同一版文件。下方为只读摘录。</p> :
        <Alert type="warning" showIcon title={notes[status]}/>}
    <section className="reading-archive-excerpt" aria-label="归档只读摘录">
      {draft.blocks.map((block,index)=><article key={index}>
        <small>{block.position}</small>
        {block.image && <img src={block.image} alt={block.text} loading="lazy"/>}
        <p>{block.original}</p>
      </article>)}
    </section>
  </Modal>;
}
