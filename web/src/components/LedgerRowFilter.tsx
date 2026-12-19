import { useEffect, useState } from "react";
import { AutoComplete, Button, Input, Modal, Select, Tag } from "antd";
import type { LedgerSheet } from "../api";
import { columnLabelFor } from "../ledgerLabels";
import {
  buildLedgerRowFilter, inspectLedgerRowFilter, ledgerFilterOperators, ledgerFilterSummary,
  type LedgerFilterDraft, type LedgerRowFilter,
} from "../ledgerRowFilter";
import type { createFieldLoader } from "./LedgerFields";

type FieldChoices = Awaited<ReturnType<ReturnType<typeof createFieldLoader>>>;
const blank: LedgerFilterDraft = { key: "", op: "contains", value: "" };

export default function LedgerRowFilter({ sheet, metric, load, disabled, apply }: {
  sheet: LedgerSheet;
  metric: string;
  load: ReturnType<typeof createFieldLoader>;
  disabled?: boolean;
  apply: (base: LedgerSheet, filter?: LedgerRowFilter) => void;
}) {
  const [editor, setEditor] = useState<{ sheet: LedgerSheet; metric: string; original?: LedgerFilterDraft }>();
  const [draft, setDraft] = useState<LedgerFilterDraft>(blank);
  const [choices, setChoices] = useState<FieldChoices>();
  const state = inspectLedgerRowFilter(sheet.options);
  const nameFor = (key: string) => sheet.columns.find(col => col.key === key)?.label || columnLabelFor(key);
  const edited = !!editor && (!editor.original ||
    draft.key !== editor.original.key || draft.op !== editor.original.op || draft.value !== editor.original.value);
  const result = buildLedgerRowFilter(draft);
  const stale = !!editor && (editor.sheet !== sheet || editor.metric !== metric || !!disabled);
  const ready = state.editable && !!metric.trim() && !!sheet.rows.trim() && !disabled;

  useEffect(() => {
    if (!editor) return;
    let active = true;
    setChoices(undefined);
    load(editor.metric).then(data => { if (active) setChoices(data); });
    return () => { active = false; };
  }, [editor, load]);

  const rawFields = editor ? choices?.groups.get(editor.sheet.rows.trim()) ?? [] : [];
  const keys = [...new Set([...sheet.columns.map(item => item.key), ...rawFields, draft.key].filter(Boolean))];
  const fieldOptions = keys.map(key => ({
    value: key,
    label: nameFor(key) === key ? key : `${nameFor(key)} · ${key}`,
  }));
  const save = (filter?: LedgerRowFilter) => {
    if (!editor || stale) return;
    apply(editor.sheet, filter);
    setEditor(undefined);
  };

  return <div className="ledger-cols-head">
    <span>行筛选</span>
    <span className="ledger-cols-hint">{ledgerFilterSummary(sheet.options, nameFor)}</span>
    {state.editable && <Button size="small" disabled={!ready}
      onClick={() => {
        setDraft(state.draft ?? blank);
        setEditor({ sheet, metric, original: state.draft });
      }}>{state.present ? "编辑行筛选" : "设置行筛选"}</Button>}
    {editor && <Modal title={`行筛选：${editor.sheet.sheetName || "工作表"}`} open
      onCancel={() => setEditor(undefined)}
      footer={<>
        {editor.original && <Button danger disabled={stale} onClick={() => save()}>移除行筛选</Button>}
        <Button onClick={() => setEditor(undefined)}>取消</Button>
        <Button type="primary" disabled={stale || !edited || !result}
          onClick={() => { if (result) save(result); }}>应用到当前工作表</Button>
      </>}>
      <p>只筛选当前工作表的“{editor.sheet.rows}”结果集，再按设置导出；不改指标、正文或其他工作表。</p>
      {stale && <p role="alert">工作表或指标已变化，请关闭后重新打开。</p>}
      <div className="ledger-cols-head">
        <label>筛选字段{" "}
          <AutoComplete aria-label="筛选字段" value={draft.key} placeholder="选字段或输入原始键"
            options={fieldOptions} style={{ minWidth: 180 }} disabled={stale}
            filterOption={(input, option) => String(option?.label ?? "").toLowerCase().includes(input.toLowerCase())}
            onChange={key => setDraft(prior => ({ ...prior, key }))} />
        </label>
        <label>筛选条件{" "}
          <Select aria-label="筛选条件" disabled={stale} value={draft.op} options={[...ledgerFilterOperators]}
            onChange={op => setDraft(prior => ({ ...prior, op, value: "" }))} />
        </label>
      </div>
      <div className="ledger-cols-head">
        <label>比较值{" "}
          <Input aria-label="筛选值" value={draft.value} disabled={stale}
            placeholder={draft.op === "contains" ? "要查找的文字" : "例如 0 或 40"}
            onChange={e => setDraft(prior => ({ ...prior, value: e.target.value }))} />
        </label>
      </div>
      {choices && "mock" in choices && choices.mock && <Tag color="warning">示例字段</Tag>}
      {choices?.note && <small>{choices.note}</small>}
      <p className="ledger-cols-hint">{draft.op === "contains"
        ? "按原始文本匹配，区分大小写，不是按分类精确相等。"
        : "按未格式化的数值比较；如 share_pct 的 40% 请填 40。"}</p>
      {draft.value !== "" && !result && draft.key.trim() &&
        <p role="alert">请输入有效的比较值。</p>}
    </Modal>}
  </div>;
}
