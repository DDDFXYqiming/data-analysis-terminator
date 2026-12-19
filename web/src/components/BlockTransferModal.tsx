import { useState } from "react";
import { Alert, Button, Checkbox, Modal, Radio, Select, Space } from "antd";
import type { TransferRequest } from "../blockTransfer";

type BlockChoice = { id: string; label: string; ledger?: boolean };
type SectionChoice = { label: string; value: string; blocks: BlockChoice[] };
type Options = Omit<TransferRequest, "source">;

const END = "end";

export default function BlockTransferModal({ source, initial, targets, close, apply }: {
  source: string;
  initial: string[];
  targets: SectionChoice[];
  close: () => void;
  apply: (options: Options) => Promise<string | undefined>;
}) {
  const [mode, setMode] = useState<TransferRequest["mode"]>("move");
  const [destination, setDestination] = useState(initial.length ? undefined : source);
  const [position, setPosition] = useState(END);
  const [checked, setChecked] = useState(initial);
  const [error, setError] = useState("");
  const [saving, setSaving] = useState(false);
  const from = targets.find(target => target.value === source);
  const to = targets.find(target => target.value === destination);
  const checkedIds = new Set(checked);
  const chosen = from?.blocks.filter(block => checkedIds.has(block.id)) ?? [];
  const anchors = (to?.blocks ?? []).filter(block => mode !== "move" || source !== destination || !checkedIds.has(block.id));
  const valid = !!to && chosen.length > 0 && chosen.length === checked.length
    && (position === END || anchors.some(block => block.id === position));
  const changeMode = (next: TransferRequest["mode"]) => { setMode(next); setPosition(END); setError(""); };
  const choose = (ids: string[]) => { setChecked(ids); setPosition(END); setError(""); };
  return <Modal open title="批量编排内容块" width={610} okText={mode === "move" ? "移动内容块" : "复制内容块"} cancelText="取消"
    confirmLoading={saving} okButtonProps={{ disabled: !valid }} onCancel={() => { if (!saving) close(); }}
    onOk={async () => {
      if (!to || !valid || saving) return;
      setError("");
      setSaving(true);
      try {
        const reason = await apply({ mode, destination: to.value, before: position === END ? null : position,
          blocks: chosen.map(block => block.id) });
        if (reason) setError(reason);
      } finally { setSaving(false); }
    }}>
    <p>{from?.label} · 已选 {chosen.length} 块</p>
    <Space size="small">
      <Button size="small" disabled={saving || !from?.blocks.length || chosen.length === from.blocks.length}
        onClick={() => choose(from?.blocks.map(block => block.id) ?? [])}>全选</Button>
      <Button size="small" disabled={saving || !checked.length} onClick={() => choose([])}>清空选择</Button>
    </Space>
    <Checkbox.Group aria-label="选择内容块" value={checked} disabled={saving} onChange={choose}
      style={{ display: "grid", gap: 6, maxHeight: "33vh", overflowY: "auto", marginTop: 8 }}>
      {(from?.blocks ?? []).map(block => <Checkbox key={block.id} value={block.id}>{block.label}</Checkbox>)}
    </Checkbox.Group>
    <p><Radio.Group aria-label="编排操作" value={mode} disabled={saving} onChange={e => changeMode(e.target.value)}
      options={[{ label: "移动", value: "move" }, { label: "复制", value: "copy" }]} /></p>
    <p><Select aria-label="目标小节" placeholder="选择目标小节" value={destination}
      options={targets.map(({ label, value }) => ({ label: label + (value === source ? "（当前）" : ""), value }))}
      showSearch={{ optionFilterProp: "label" }} style={{ width: "100%" }} disabled={saving}
      onChange={value => { setDestination(value); setPosition(END); setError(""); }} /></p>
    <p><Select aria-label="插入位置" value={position} style={{ width: "100%" }} disabled={!to || saving}
      options={[...anchors.map((block, i) => ({ value: block.id, label: (i === 0 ? "开头 · " : "") + "在「" + block.label + "」前" })),
        { value: END, label: "放在小节末尾" }]}
      onChange={value => { setPosition(value); setError(""); }} /></p>
    <p>保留选中块的相对顺序和配置；整批操作可以一次撤销。图表编号保存后重新生成，不改写手写编号。</p>
    {mode === "copy" && chosen.some(block => block.ledger) && <p>复制出的仅台账内容使用独立工作表，避免重复追加到原表。</p>}
    {error && <Alert type="warning" title={error} />}
  </Modal>;
}
