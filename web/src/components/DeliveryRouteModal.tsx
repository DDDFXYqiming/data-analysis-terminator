import { useEffect, useMemo, useState } from "react";
import { Alert, Button, Input, Modal, Radio } from "antd";
import { fetchOpeningLedgers, type Ledger } from "../api";
import type { Block } from "../types";
import WordDocumentCompare from "./WordDocumentCompare";
import type { TransferSection } from "../blockTransfer";
import { planDeliveryRoute, routeBlocks, routeMode, routeRefNames, sheetProblem, type RouteDecision, type RouteEdit } from "../deliveryRouting";

const labels = { body: "仅正文", both: "正文和 Excel", ledger: "仅 Excel 数据", hidden: "暂不输出" } as const;
const kinds: Record<string, string> = { chart:"图", table:"普通表", catalog:"目录型表", pairs:"嵌套对照",
  pairs_long:"长交叉表", row:"并排组", text:"导语/正文", template:"文字模板", scope:"口径说明", findings:"发现" };

export function DeliveryRouteModal({ profile, sections, initial, identify, ledgers, onClose, onApply }: {
  profile: string;
  sections: TransferSection[];
  initial: string;
  identify: (block: Block) => string;
  ledgers?: Ledger[];
  onClose: () => void;
  onApply: (edit: RouteEdit, names: string[], decision: RouteDecision | undefined, impactSignature: string) => string | undefined;
}) {
  const blocks = useMemo(() => routeBlocks(sections, identify), [sections, identify]);
  const [edit, setEdit] = useState<RouteEdit>();
  const [decision, setDecision] = useState<RouteDecision>();
  const [saved, setSaved] = useState<Ledger[]>();
  const [error, setError] = useState("");
  const [loadFailed, setLoadFailed] = useState(false);
  const [compare, setCompare] = useState(false);
  useEffect(() => {
    if (ledgers) return;
    let active = true;
    fetchOpeningLedgers(profile).then(value => { if (active) setSaved(value.ledgers); })
      .catch(() => { if (active) setLoadFailed(true); });
    return () => { active = false; };
  }, [profile, ledgers]);
  const current = blocks.find(b => b.id === (edit?.id ?? initial)) ?? blocks[0];
  const routing = current ? routeMode(current) : "body";
  const value = edit ?? (current && { id: current.id, mode: routing,
    title: String(current.cfg.title ?? ""), sheet: String(current.cfg.ledger_sheet ?? "") });
  const update = (patch: Partial<RouteEdit>) => {
    if (!value) return;
    setEdit({ ...value, ...patch }); setDecision(undefined); setError("");
  };
  const names = (ledgers ?? saved ?? []).flatMap(ledger => ledger.sheets.map(sheet => sheet.sheetName || ledger.key));
  const problem = current && sheetProblem(current);
  const workbook = value && ["both", "ledger"].includes(value.mode);
  const plan = value ? planDeliveryRoute(sections, value, identify, names, decision) : undefined;
  const changed = value && current && (value.mode !== routing || value.title !== String(current.cfg.title ?? "")
    || !!workbook && value.sheet !== String(current.cfg.ledger_sheet ?? ""));
  const refs = plan?.impacts ?? [];
  const title = current && (String(current.cfg.title || "") || kinds[current.type] || current.type);
  const privateError = plan?.error || error || (workbook && loadFailed ? "未能核对现有工作表名称，请重开后重试" : "");
  return <Modal title="按小节核对交付去向" open width={900} onCancel={onClose} cancelText="取消"
    okText="应用到草稿" okButtonProps={{ disabled: !changed || !!privateError || !!refs.length && !decision || !!workbook && !(saved || ledgers) }}
    onOk={() => {
      if (!value || !plan || plan.error || refs.length && !decision) return;
      const failed = onApply(value, names, decision, JSON.stringify(refs));
      if (failed) setError(failed); else onClose();
    }}>
    <p className="muted">这里列的是当前配置，不预报实际表号或生成数。正式 Excel 内可用目录跳转。</p>
    <details onToggle={e => setCompare(e.currentTarget.open)}><summary>核对两份实际 Word 的逐节对象差异</summary>
      {compare && <WordDocumentCompare/>}
    </details>
    <nav aria-label="逐节输出对象" style={{maxHeight: 245, overflow: "auto"}}>
      {sections.map(section => <section key={section.id} aria-label={section.title}>
        <strong>{section.title}</strong>{" "}
        <span className="muted">正文 {blocks.filter(b => b.section.id === section.id && b.type !== "row"
          && !b.root.config.ledger_only && ["body", "both"].includes(routeMode(b))).length} 项 · Excel {blocks.filter(b =>
            b.section.id === section.id && (b.child === undefined || !b.root.config.ledger_only) && ["both", "ledger"].includes(routeMode(b))).length} 项</span><ul>
          {blocks.filter(b => b.section.id === section.id).map((b, index) => {
            const title = String(b.cfg.title || "") || kinds[b.type] || b.type;
            const refs = routeRefNames(b);
            return <li key={b.id} style={{marginLeft: b.child === undefined ? 0 : 22}}>
              <Button type={b.id === current?.id ? "primary" : "link"} size="small"
                aria-label={"选择交付对象 " + title} onClick={() => {
                  setEdit({ id:b.id, mode:routeMode(b), title:String(b.cfg.title || ""), sheet:String(b.cfg.ledger_sheet || "") });
                  setDecision(undefined); setError("");
                }}>{index + 1}. {title}</Button>
              <span> · {kinds[b.type] || b.type} · {labels[routeMode(b)]}
                {b.metric ? " · " + b.metric : ""}{b.cfg.ledger_sheet && ["both", "ledger"].includes(routeMode(b))
                  ? " → " + String(b.cfg.ledger_sheet) : ""}</span>
              {refs.length > 0 && <div className="muted">还有编号引用：{refs.join("；")}</div>}
            </li>;
          })}
        </ul>
      </section>)}
    </nav>
    {value && current && <section aria-label="调整当前对象">
      <h3>{title}</h3>
      {current.metric && <p className="muted">指标 <code>{current.metric}</code>{typeof current.cfg.rows === "string"
        && <> · 行集 <code>{current.cfg.rows}</code></>}
        {typeof current.cfg.limit === "number" && <> · 正文最多 {current.cfg.limit} 行</>}
      </p>}
      {current.type !== "row" && <label>对象标题
        <Input aria-label="交付对象标题" value={value.title} onChange={e => update({ title:e.target.value })}/></label>}
      <Radio.Group aria-label="交付位置" value={value.mode} onChange={e => update({ mode:e.target.value })}>
        {(Object.entries(labels) as [RouteEdit["mode"], string][]).map(([k, name]) => <Radio value={k} key={k}
          disabled={["both", "ledger"].includes(k) && !!problem && value.mode !== k}>{name}</Radio>)}
      </Radio.Group>
      {problem && <p className="muted">{problem}</p>}
      {workbook && <>
        <label>Excel 工作表
          <Input aria-label="交付目标工作表" value={value.sheet} onChange={e => update({ sheet:e.target.value })}/></label>
        <p className="muted">{current.type === "pairs" || current.type === "pairs_long"
          ? "复用长交叉表的父子键、列名、单位和台账独立行数设置。"
          : "只写明确绑定的原始返回行和列，不沿用正文前 N；返回行不等于业务全量。"}</p>
      </>}
      {refs.length > 0 && <section aria-label="需要确认的编号引用">
        <h4>{refs.some(ref => ref.workbookLink) ? "" : "同章 "}{refs.length} 处配置引用受影响</h4>
        <Radio.Group aria-label="引用处理方式" value={decision} onChange={e => setDecision(e.target.value)}>
          {(workbook || value.mode === "body") && <Radio value="rewrite">{workbook && (value.mode === "ledger" || refs.some(ref => ref.workbookLink))
            ? "改写到这个 Excel 工作表" : "改写到这个对象的新标题"}</Radio>}
          <Radio value="hide">暂不输出下面的关联文字</Radio>
        </Radio.Group>
        <ul>{refs.map(({ id, section, slot, item, copy, after }) => <li key={[id, slot, item].join(":")}>
          <strong>{section}</strong>：<span>{copy}</span><br/>改后：<span>{after}</span>
        </li>)}</ul>
      </section>}
      {plan?.manualSheets.length ? <p className="muted">「{plan.manualSheets.join("、")}」的逐项段中还有同名手写文字，未自动修改，请核对。</p> : null}
      {privateError && <Alert type="warning" showIcon title={privateError}/>}
    </section>}
  </Modal>;
}
