import { useState } from "react";
import { Button, Input, Select, Space } from "antd";
import { RightPanel, type RightPanelTab } from "./RightPanel";
import type { Chapter } from "../types";
import "./ChapterOverview.css";

type Values = Record<string, Record<string, string>>;

export function overviewText(text: string, values: Values) {
  return text.replace(/\{\{?([A-Za-z_][\w-]*)(?:::|\.)([A-Za-z_][\w.-]*)(?::([a-z][a-z0-9_]*))?\}\}?([ \t]*(?:个百分点|小时|分钟|万元|千元|万件|万条|%|％|秒|元|万|条|件|次|人))?/g,
    (_, metric: string, field: string, format: string | undefined, unit = "") => {
      const real = format === undefined ? values[metric]?.[field] : undefined;
      return real !== undefined ? real + unit : "待核对";
    });
}

export function ChapterOverviewHeading({chapter, values, stale, onEdit}: {
  chapter: Chapter; values: Values; stale?: boolean; onEdit?: () => void;
}) {
  if (!chapter.overview?.trim()) return null;
  const reviewed = !stale && chapter.overviewPreview?.source === chapter.overview ? chapter.overviewPreview : null;
  return <section className="canvas-chapter-overview" aria-label="章节概要">
    <h2>{chapter.title}</h2>
    <div>{reviewed?.text ?? overviewText(chapter.overview, values)}</div>
    {!!reviewed?.issues.length && <ul aria-label="章节概要待核对">
      {reviewed.issues.map(({metric, ref, reason}, i) => <li key={i}>{metric ? metric + " · " : ""}{ref} · {reason}</li>)}
    </ul>}
    {onEdit && <Button type="link" size="small" onClick={onEdit}>编辑章节概要</Button>}
  </section>;
}

export default function ChapterOverview({chapter, values, labels, disabled, onChange, onClose, tabs, onTabChange}: {
  chapter: Chapter; values: Values; labels: Record<string,string>; disabled?: boolean; onChange: (text:string)=>void;
  onClose:()=>void; tabs:RightPanelTab[]; onTabChange:(name:string)=>void;
}) {
  const [field,setField] = useState<string>();
  const [cursor,setCursor] = useState<number>();
  const text = chapter.overview || "";
  const options = Object.entries(values).flatMap(([metric, fields]) =>
    Object.entries(fields).map(([key, value]) => ({
      value: "{" + metric + "." + key + "}", label: (labels[metric] ?? metric)+" · "+key+"（"+value+"）",
    })));
  function insert() {
    if (!field) return;
    const position = cursor ?? text.length;
    const next = text.slice(0,position) + field + text.slice(position);
    if (next.length<=4000) {
      onChange(next);
      setCursor(position+field.length);
    }
  }
  return <RightPanel onClose={onClose} tabs={tabs} activeTab="inspector" onTabChange={onTabChange}>
    <section className="chapter-overview-editor" aria-label="章节属性">
      <h3>章节属性</h3>
      <p>{chapter.title}</p>
      <label>章节概要
        <Input.TextArea aria-label="章节概要" rows={6} showCount maxLength={4000} value={text} disabled={disabled}
          onSelect={e=>setCursor(e.currentTarget.selectionStart)}
          onChange={e=>{setCursor(e.target.selectionStart);onChange(e.target.value);}}
          placeholder="本章聚焦……共设 N 个小节，依次从……展开。"/>
      </label>
      <Space wrap>
        <Select aria-label="插入指标字段" showSearch optionFilterProp="label" options={options}
          value={field} onChange={setField} disabled={disabled||!options.length} placeholder="选择指标字段"
          style={{minWidth:185,maxWidth:265}}/>
        <Button disabled={disabled||!field||text.length+field.length>4000} onClick={insert}>插入指标值</Button>
      </Space>
      <p>可用 {"{指标标识.字段}"}；列表或固定精度示例：{"{rank::items.0.share_pct:pct}"}、
        {"{volume::total:fixed2}"}。将示例标识换成实际指标，保存并重新取数后核对。</p>
    </section>
  </RightPanel>;
}
