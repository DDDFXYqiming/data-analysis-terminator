import { Button, Modal } from "antd";
import type { ProfilePlan } from "../api";

type Section = { id: string; title: string; metrics: string[] };
type Chapter = { id: string; title: string; sections: Section[] };

export function PlanSupplement({ current, proposed, open, onAccept, onReject, onClose }: {
  current: ProfilePlan;
  proposed: ProfilePlan;
  open: boolean;
  onAccept: () => void;
  onReject: () => void;
  onClose: () => void;
}) {
  const fields = proposed.fields?.slice(current.fields?.length ?? 0) ?? [];
  const metrics = proposed.metrics?.slice(current.metrics?.length ?? 0) ?? [];
  const original = new Map(((current.chapters ?? []) as Chapter[]).map(ch => [ch.id, ch]));
  const chapters = ((proposed.chapters ?? []) as Chapter[]).map(ch => ({
    ...ch, isNew: !original.has(ch.id),
    sections: ch.sections.slice(original.get(ch.id)?.sections.length ?? 0),
  })).filter(ch => ch.isNew || ch.sections.length);
  const sections = Object.fromEntries(chapters.flatMap(ch =>
    ch.sections.map(section => [section.id, proposed.sections?.[section.id]])));
  return (
    <Modal title="审阅 AI 补充内容" open={open} onCancel={onClose} width={700} centered
      footer={[
        <Button key="later" onClick={onClose}>稍后再看</Button>,
        <Button key="reject" onClick={onReject}>保留原方案</Button>,
        <Button key="accept" type="primary" onClick={onAccept}>采纳补充</Button>,
      ]}>
      <div className="plan-review">
        <p>「{current.title || current.name}」原有内容和你的修改都会保留。采纳后仍需确认创建。</p>
        {!!fields.length && <section className="plan-section">
          <b>新增字段</b>
          {fields.map(f => <div key={f.name}>{f.name} · {f.type}{f.alias ? " · 来源表头 " + f.alias : ""}</div>)}
        </section>}
        {!!metrics.length && <section className="plan-section">
          <b>新增指标</b>
          {metrics.map(m => <div key={String(m.id)}>{String(m.id)} · {String(m.module)}</div>)}
        </section>}
        {chapters.map(ch => <section className="plan-section" key={ch.id}>
          <b>{ch.isNew ? "新增章节" : "补充原章节"} · {ch.title || ch.id}</b>
          {ch.sections.map(sec => <div key={sec.id}>新增小节「{sec.title || sec.id}」{sec.metrics?.length ? " · 绑定 " + sec.metrics.join("、") : ""}</div>)}
        </section>)}
        <details>
          <summary>查看新增参数和内容块</summary>
          <pre style={{ whiteSpace: "pre-wrap", overflowWrap: "anywhere" }}>{JSON.stringify({ fields, metrics, chapters, sections }, null, 2)}</pre>
        </details>
      </div>
    </Modal>
  );
}
