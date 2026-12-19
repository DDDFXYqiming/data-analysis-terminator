import { useState } from "react";
import { Button, Checkbox, Input, InputNumber, Modal, Select } from "antd";
import type { Ledger } from "../api";
import { commonColumnKeys, planSheetBatch, targetSheets, type LinkedSheets, type Move } from "../ledgerSheetBatch";

const moveOptions = [
  { value: "keep", label: "保持原位" },
  { value: "first", label: "移到最前" },
  { value: "last", label: "移到最后" },
] as const;

type Props = { drafts: Ledger[]; links: LinkedSheets; stale: boolean; open: boolean; onClosed: () => void; onCancel: () => void; onApply: (drafts: Ledger[]) => void };

export function LedgerSheetBatch({ drafts, links, stale, open, onClosed, onCancel, onApply }: Props) {
  const [selected, setSelected] = useState<string[]>([]);
  const [prefix, setPrefix] = useState("");
  const [numbered, setNumbered] = useState(false);
  const [start, setStart] = useState<number | null>(1);
  const [sheetMove, setSheetMove] = useState<Move>("keep");
  const [columnKey, setColumnKey] = useState("");
  const [columnLabel, setColumnLabel] = useState("");
  const [columnMove, setColumnMove] = useState<Move>("keep");
  const targets = targetSheets(drafts);
  const chosen = new Set(selected);
  const selectedTargets = targets.filter(target => chosen.has(target.id));
  const common = commonColumnKeys(selectedTargets);
  const columnRequested = Boolean(columnLabel.trim() || columnMove !== "keep");
  let error = "";
  let plan: ReturnType<typeof planSheetBatch> | undefined;
  if (stale) error = "草稿已变化，请关闭后重新核对";
  else if (selected.length) {
    if (numbered && start === null) error = "请输入起始序号";
    else if (columnRequested && !columnKey) error = "请选择要调整的共同字段";
    else {
      try {
        plan = planSheetBatch(drafts, {
          selected, prefix, sequence: numbered ? start ?? undefined : undefined, sheetMove,
          column: columnRequested ? { key: columnKey, label: columnLabel, move: columnMove } : undefined,
        }, links);
      } catch (e) {
        error = e instanceof Error ? e.message : "无法批量编排";
      }
    }
  }

  return <Modal title="批量编排工作表" open={open} afterClose={onClosed} destroyOnHidden width={720}
    okText="应用到台账草稿" cancelText="取消" okButtonProps={{ disabled: !plan?.changed || Boolean(error) }}
    onCancel={onCancel} onOk={() => { if (plan?.changed && !error) onApply(plan.drafts); }}>
    <p>先选择工作表，再核对名称、表序和共同列。应用只改草稿，仍需保存修改。</p>
    <div className="ledger-batch-select">
      <Button size="small" onClick={() => setSelected(targets.map(t => t.id))}>全选工作表</Button>
      <Button size="small" onClick={() => setSelected([])} disabled={!selected.length}>清空选择</Button>
      <span aria-live="polite">已选 {selected.length} / {targets.length} 张</span>
    </div>
    <div className="ledger-batch-targets" role="group" aria-label="选择要编排的工作表">
      {targets.map(t => <Checkbox key={t.id} checked={chosen.has(t.id)} onChange={e =>
        setSelected(prev => e.target.checked ? [...prev, t.id] : prev.filter(id => id !== t.id))}>
        <strong>{t.name}</strong> <span className="dry-run-meta">{t.ledger} · 第 {t.position} 张</span>
      </Checkbox>)}
    </div>
    <div className="ledger-batch-settings">
      <label>名称前缀 <Input aria-label="名称前缀" placeholder="可填章节号，如 2.3" value={prefix}
        onChange={e => setPrefix(e.target.value)} maxLength={31}/></label>
      <label><Checkbox checked={numbered} onChange={e => setNumbered(e.target.checked)}>添加连续编号</Checkbox>
        <InputNumber aria-label="起始序号" min={1} max={9999} precision={0} disabled={!numbered}
          value={start} onChange={setStart}/></label>
      <label>各台账内表序 <Select<Move> aria-label="各台账内表序" options={[...moveOptions]}
        value={sheetMove} onChange={setSheetMove}/></label>
      <label>共同字段 <Select<string> aria-label="共同字段" placeholder="按原字段键选择" allowClear
        value={columnKey || undefined} options={[...new Set([...common, ...(columnKey ? [columnKey] : [])])].map(key => ({
          value: key, label: key, disabled: !common.includes(key),
        }))}
        onChange={key => setColumnKey(key ?? "")}/></label>
      <label>统一列名 <Input aria-label="统一列名" placeholder="不填则保留原列名" value={columnLabel}
        onChange={e => setColumnLabel(e.target.value)} maxLength={100}/></label>
      <label>共同列位置 <Select<Move> aria-label="共同列位置" options={[...moveOptions]}
        value={columnMove} onChange={setColumnMove}/></label>
    </div>
    <p className="dry-run-meta">表序只在各自台账内调整，所选表的相对顺序不变；不改变指标、结果集、筛选、范围或续表。</p>
    {error && <p className="dry-run-error" role="alert">{error}</p>}
    {plan?.changed && <div className="ledger-batch-preview" aria-label="批改预览">
      <table className="dry-run-table">
        <thead><tr><th>台账</th><th>工作表</th><th>表序</th><th>共同列</th></tr></thead>
        <tbody>{plan.preview.map(row => <tr key={row.id}>
          <td>{row.ledger}</td>
          <td>{row.before === row.name ? row.name : <>{row.before} → <strong>{row.name}</strong></>}</td>
          <td>{row.oldPosition === row.position ? row.position : `${row.oldPosition} → ${row.position}`}</td>
          <td>{row.column ? `${row.column.before === row.column.label ? row.column.label :
            row.column.before + " → " + row.column.label} · 第 ${row.column.position} 列` : "不变"}</td>
        </tr>)}</tbody>
      </table>
    </div>}
    {selected.length > 0 && !error && !plan?.changed && <p className="dry-run-meta">当前设置不会改变草稿。</p>}
  </Modal>;
}
