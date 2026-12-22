import { useState } from "react";
import { Button, Input, Select } from "antd";

export type ImportSetupPane = "identity" | "index";
export type ImportSetupChange = { identity_fields: string[] } | { es_index: string };

type FieldChoice = { value: string; label: string };

export default function ImportDataSetup({ pane, fields, keys, busy, close, save }: {
  pane: ImportSetupPane;
  fields: FieldChoice[];
  keys: string[];
  busy: boolean;
  close: () => void;
  save: (value: ImportSetupChange) => Promise<void>;
}) {
  const [identity, setIdentity] = useState(keys);
  const [index, setIndex] = useState("");
  const [error, setError] = useState("");
  const isIdentity = pane === "identity";
  const concreteIndex = /^[a-z0-9][a-z0-9._-]{0,254}$/.test(index.trim());
  const valid = isIdentity ? identity.length > 0 && identity.length <= 8 : concreteIndex;
  const label = isIdentity ? "用哪些列区分记录？" : "导入要写到哪里？";
  return <section className="import-setup" role="region" aria-label={label}>
    <strong>{label}</strong>
    {isIdentity ? <>
      <p>选一列或几列，组合起来能唯一对应一条记录。例如工单号。选中不代表立刻导入。</p>
      {fields.length ? <Select mode="multiple" options={fields} maxCount={8} autoFocus
        value={identity} onChange={setIdentity} disabled={busy}
        aria-label="选择记录标识列" placeholder="选择能区分每条记录的列" /> :
        <p>数据结构里还没有可选的标识列。可先在数据结构添加字段，或先按整行追加。</p>}
    </> : <>
      <p>填一个具体的写入位置。只保存到这份方案，不修改系统默认位置，也不会立刻写入数据。</p>
      <Input autoFocus aria-label="写入位置名称" value={index} onChange={event => setIndex(event.target.value)}
        maxLength={255} disabled={busy} placeholder="例如：sample_orders" />
      {index.trim() && !concreteIndex && <p role="status">用小写字母或数字开头，可包含点、下划线和短横线。</p>}
    </>}
    {error && <p role="alert">{error}</p>}
    <div className="import-setup-actions">
      <Button size="small" disabled={busy} onClick={close}>返回导入</Button>
      <Button size="small" type="primary" disabled={!valid} loading={busy} onClick={async () => {
        setError("");
        try {
          await save(isIdentity ? { identity_fields: identity } : { es_index: index.trim() });
        } catch (err) {
          setError(err instanceof Error ? err.message : "暂时无法保存，请稍后再试。");
        }
      }}>{isIdentity ? "保存记录标识" : "保存写入位置"}</Button>
    </div>
  </section>;
}
