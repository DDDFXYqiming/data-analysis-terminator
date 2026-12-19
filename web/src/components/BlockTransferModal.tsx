import { useState } from "react";
import { Alert, Modal, Radio, Select } from "antd";
import type { TransferRequest } from "../blockTransfer";

export default function BlockTransferModal({ title, targets, hasLedger, close, apply }: {
  title: string;
  targets: { label: string; value: string }[];
  hasLedger: boolean;
  close: () => void;
  apply: (options: Pick<TransferRequest, "destination" | "mode" | "atStart">) => Promise<string | undefined>;
}) {
  const [mode, setMode] = useState<TransferRequest["mode"]>("move");
  const [destination, setDestination] = useState<string>();
  const [atStart, setAtStart] = useState(false);
  const [error, setError] = useState("");
  const [saving, setSaving] = useState(false);
  const valid = !!destination && targets.some(target => target.value === destination);
  return <Modal open title="移动或复制到其他小节" okText={mode === "move" ? "移动内容块" : "复制内容块"} cancelText="取消"
    confirmLoading={saving} okButtonProps={{ disabled: !valid }} onCancel={() => { if (!saving) close(); }}
    onOk={async () => {
      if (!destination || !valid || saving) return;
      setError("");
      setSaving(true);
      try {
        const reason = await apply({ mode, destination, atStart });
        if (reason) setError(reason);
      } finally { setSaving(false); }
    }}>
    <p>「{title}」的字段、数据范围、顺序和样式会一并保留，不改动指标配置。</p>
    <p><Radio.Group aria-label="跨节操作" value={mode} disabled={saving} onChange={e => { setMode(e.target.value); setError(""); }}
      options={[{ label: "移动", value: "move" }, { label: "复制", value: "copy" }]} /></p>
    <p><Select aria-label="目标小节" placeholder="选择目标小节" value={destination} options={targets}
      showSearch={{ optionFilterProp: "label" }} style={{ width: "100%" }} disabled={saving}
      onChange={value => { setDestination(value); setError(""); }} /></p>
    <p><Radio.Group aria-label="插入位置" value={atStart ? "start" : "end"} disabled={saving}
      onChange={e => setAtStart(e.target.value === "start")}
      options={[{ label: "放在小节开头", value: "start" }, { label: "放在小节末尾", value: "end" }]} /></p>
    {mode === "copy" && hasLedger && <p>复制出的仅台账内容会使用独立工作表，避免向原工作表重复追加数据。</p>}
    <p>保存后按新顺序重新生成图表编号。手写的图号或表号不会自动改写。</p>
    {error && <Alert type="warning" title={error} />}
  </Modal>;
}
