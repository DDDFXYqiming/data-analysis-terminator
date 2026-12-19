import { useState } from "react";
import { Checkbox, Input, InputNumber, Modal, Radio, Select } from "antd";
import type { Ledger } from "../api";
import { COMPOSE_MAX_SOURCES, composeTargets, compositionOf, planComposition, type DuplicateRows } from "../ledgerCompose";
import { commonColumnKeys, type LinkedSheets } from "../ledgerSheetBatch";

type Props = {
  drafts: Ledger[]; links: LinkedSheets; selected?: { li: number; si: number };
  open: boolean; stale: boolean; onClose: () => void; onClosed: () => void;
  onApply: (result: ReturnType<typeof planComposition>) => void;
};
export default function LedgerComposeEditor({ drafts, links, selected, open, stale, onClose, onClosed, onApply }: Props) {
  const before = selected ? drafts[selected.li]?.sheets[selected.si] : undefined;
  const original = before && compositionOf(before);
  const [title, setTitle] = useState(before?.sheetName ?? "");
  const [sources, setSources] = useState<string[]>(original?.sources ?? []);
  const [keys, setKeys] = useState(before?.columns.map(c => c.key) ?? []);
  const [labels, setLabels] = useState(Object.fromEntries(before?.columns.map(c => [c.key, c.label]) ?? []));
  const [duplicates, setDuplicates] = useState<DuplicateRows>(original?.duplicates ?? "keep");
  const [pageRows, setPageRows] = useState<number | null>(typeof before?.options.page_rows === "number" ? before.options.page_rows : null);
  const [understood, setUnderstood] = useState(false);
  const targets = composeTargets(drafts, links);
  const common = commonColumnKeys(sources.map(name => targets.find(x => x.name === name)).filter(x => !!x));
  let error = "", result: ReturnType<typeof planComposition> | undefined;
  if (stale) error = "台账草稿已变化，请重新打开合并设置";
  else if (title.trim() && sources.length >= 2 && keys.length) {
    try { result = planComposition(drafts, { title, sources, keys, labels, duplicates, pageRows: pageRows ?? undefined }, links, selected); }
    catch (e) { error = e instanceof Error ? e.message : "无法合并这些工作表"; }
  }
  return <Modal title={before ? "编辑合并工作表" : "合并工作表"} open={open} afterClose={onClosed} destroyOnHidden
    onCancel={onClose} okText="应用到台账草稿" okButtonProps={{ disabled: !result || !understood }}
    onOk={() => { if (result && understood) onApply(result); }}>
    <p>新表按来源顺序合并已选导出行，不覆盖原表，不合计或换算数值。续表仍按各自容量生成。</p>
    <div className="ledger-batch-settings">
      <label>合并表名 <Input aria-label="合并表名" value={title} maxLength={31} onChange={e => setTitle(e.target.value)}/></label>
      <label>每张最多数据行 <InputNumber aria-label="合并表每张最多数据行" value={pageRows} min={1} max={1_048_575}
        precision={0} placeholder="Excel 上限" onChange={setPageRows}/></label>
    </div>
    <p><label>来源工作表（按选择顺序） <Select<string[]> style={{ width: "100%" }} aria-label="合并来源工作表"
      mode="multiple" value={sources} maxCount={COMPOSE_MAX_SOURCES}
      options={targets.map(target => ({ value: target.name, label: target.error ? `${target.name}（${target.error}）` : target.name,
        disabled: Boolean(target.error) }))}
      onChange={next => {
        setSources(next);
        const newCommon = commonColumnKeys(next.map(name => targets.find(x => x.name === name)).filter(x => !!x));
        setKeys(keys.filter(key => newCommon.includes(key)));
        setUnderstood(false);
      }}/></label></p>
    <p><label>共同字段（按选择顺序） <Select<string[]> style={{ width: "100%" }} aria-label="合并共同字段"
      mode="multiple" value={keys} options={common.map(key => ({ label: key, value: key }))}
      onChange={next => { setKeys(next); setUnderstood(false); }}/></label></p>
    <div className="ledger-batch-settings">
      {keys.map(key => <label key={key}>{key} 列名<Input aria-label={`${key} 合并列名`}
        value={labels[key] ?? ""} placeholder="保留首个来源的列名" maxLength={100}
        onChange={e => setLabels(prev => ({ ...prev, [key]: e.target.value }))}/></label>)}
    </div>
    <Radio.Group aria-label="重行处理" value={duplicates} onChange={e => setDuplicates(e.target.value)}>
      <Radio value="keep">保留重行</Radio><Radio value="exact">整行值和类型都相同才去重</Radio>
    </Radio.Group>
    <p className="dry-run-meta">新表会保留来源工作表和写入前的来源记录数；不支持嵌套、动态拆分或正文同名追加的表。</p>
    <Checkbox checked={understood} onChange={e => setUnderstood(e.target.checked)}>确认所选共同字段的业务含义和单位一致</Checkbox>
    {error && <p className="dry-run-error" role="alert">{error}</p>}
  </Modal>;
}
