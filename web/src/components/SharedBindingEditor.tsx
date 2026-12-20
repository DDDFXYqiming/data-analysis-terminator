import { useEffect, useRef, useState } from "react";
import { Alert, Button, Space } from "antd";
import { fetchProfile } from "../api";
import type { BindingCandidate, SharedDeclared, SharedSlot } from "../businessRules";
import { confirmAction } from "../operations";

const keyOf = (row: Pick<SharedSlot, "metric" | "measure" | "denominator">) =>
  JSON.stringify([row.metric, row.measure, row.denominator]);
const slotOf = (row: BindingCandidate): SharedSlot =>
  ({ metric: row.metric, measure: row.measure, denominator: row.denominator, mode: "follow", version: null });

export function SharedBindingEditor({ profile, prior, candidates, versions, onClosed, onSaved }: {
  profile: string;
  prior?: SharedDeclared;
  candidates: Record<string, BindingCandidate[]>;
  versions: number[];
  onClosed: () => void;
  onSaved: (rule: string) => void;
}) {
  const fields = Object.keys(candidates);
  const [id, setId] = useState(prior?.id ?? "");
  const [field, setField] = useState(prior?.field ?? "");
  const [title, setTitle] = useState(prior?.label ?? "");
  const [unit, setUnit] = useState(prior?.unit ?? "");
  const [op, setOp] = useState(prior?.baseline.op ?? "gt");
  const [value, setValue] = useState(prior ? String(prior.baseline.value) : "");
  const [slots, setSlots] = useState<SharedSlot[]>(prior?.bindings ?? []);
  const [pendingSlot, setPendingSlot] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const live = useRef(true);
  const locked = useRef(false);
  useEffect(() => {
    live.current = true;
    return () => { live.current = false; };
  }, [profile]);

  const options = (candidates[field] ?? []).filter(
    row => (!row.owner || row.owner === prior?.id) && !slots.some(x => x.metric === row.metric && x.measure === row.measure));
  const ready = /^[A-Za-z_][A-Za-z0-9_.-]{0,63}$/.test(id) && !!field && !!title.trim() && !!unit.trim() &&
    value.trim() !== "" && Number.isFinite(Number(value)) && slots.some(x => x.mode === "follow") &&
    slots.every(x => x.mode !== "fixed" || x.version != null);

  function changeSlot(index: number, delta: Partial<SharedSlot>) {
    setSlots(rows => rows.map((row, position) => position === index ? { ...row, ...delta } : row));
  }

  async function review() {
    if (locked.current || !ready) return;
    locked.current = true;
    setBusy(true); setError("");
    try {
      const current = await fetchProfile(profile);
      if (!live.current) return;
      const declaration = prior ? { ...prior, bindings: slots } : {
        id, field, label: title.trim(), unit: unit.trim(), baseline: { op, value: Number(value) }, bindings: slots,
      };
      const saved = await confirmAction({
        kind: "shared-bindings", profile, revision: current.revision, declaration, replace: !!prior,
      }, () => live.current);
      if (saved && live.current) onSaved(id);
    } catch (err) {
      if (live.current) setError(err instanceof Error ? err.message : String(err));
    } finally {
      locked.current = false;
      if (live.current) setBusy(false);
    }
  }

  return <section aria-label="显式共享规则绑定">
    <p>只绑定明确选择的原始数值度量；仅有标签时不能重算。改变跟随目标不会继承此前的批准。</p>
    {error && <Alert type="error" showIcon message={error}/>}
    {prior ? <p>调整「{prior.label}」的绑定，已有字段、单位及初始条件保持不变。</p> :
      <Space direction="vertical">
        <label>规则 ID <input aria-label="共享绑定规则 ID" value={id} disabled={busy} maxLength={64}
          onChange={e => setId(e.target.value)}/></label>
        <label>业务名称 <input aria-label="共享绑定业务名称" value={title} disabled={busy} maxLength={80}
          onChange={e => setTitle(e.target.value)}/></label>
        <label>原始数值字段{" "}<select aria-label="共享绑定原始字段" value={field} disabled={busy}
          onChange={e => { setField(e.target.value); setSlots([]); setPendingSlot(""); }}>
          <option value="">请选择</option>
          {fields.map(name => <option key={name} value={name}>{name}</option>)}
        </select></label>
        <label>单位 <input aria-label="共享绑定单位" value={unit} disabled={busy} maxLength={30}
          onChange={e => setUnit(e.target.value)}/></label>
        <Space>
          <label>初始条件{" "}<select aria-label="共享绑定初始条件" value={op} disabled={busy}
            onChange={e => setOp(e.target.value as SharedDeclared["baseline"]["op"])}>
            <option value="gt">严格大于 &gt;</option><option value="gte">大于等于 ≥</option>
            <option value="lt">严格小于 &lt;</option><option value="lte">小于等于 ≤</option>
          </select></label>
          <label>阈值 <input aria-label="共享绑定初始阈值" type="number" step="any" value={value}
            disabled={busy} onChange={e => setValue(e.target.value)}/></label>
        </Space>
      </Space>}
    <p>
      <label>明确选择度量{" "}<select aria-label="共享绑定度量候选" value={pendingSlot}
        disabled={busy || !options.length} onChange={e => setPendingSlot(e.target.value)}>
        <option value="">请选择</option>
        {options.map(row => <option key={keyOf(row)} value={keyOf(row)}>
          {row.title} ({row.metric}) · {row.measure} / {row.denominator}
        </option>)}
      </select></label>{" "}
      <Button disabled={busy || !pendingSlot || slots.length >= 30} onClick={() => {
        const picked = options.find(row => keyOf(row) === pendingSlot);
        if (picked) setSlots(rows => [...rows, slotOf(picked)]);
        setPendingSlot("");
      }}>添加选中度量</Button>
    </p>
    <ul aria-label="本次选择的共享绑定">
      {slots.map((row, index) => {
        const label = `${row.metric}/${row.measure}`;
        return <li key={keyOf(row)}>
          {label} · 有效分母 {row.denominator}{" "}
          <select aria-label={`共享绑定模式 ${label}`} value={row.mode} disabled={busy}
            onChange={e => changeSlot(index, { mode: e.target.value as SharedSlot["mode"], version: null })}>
            <option value="follow">跟随</option><option value="baseline">基准对照</option>
            {(versions.length > 0 || row.mode === "fixed") && <option value="fixed">固定确认版</option>}
          </select>{" "}
          {row.mode === "fixed" && <select aria-label={`共享绑定固定版本 ${label}`}
            value={row.version ?? ""} disabled={busy}
            onChange={e => changeSlot(index, { version: e.target.value ? Number(e.target.value) : null })}>
            <option value="">请选择</option>
            {[...new Set([...versions, ...(row.version ? [row.version] : [])])].map(v => <option key={v} value={v}>v{v}</option>)}
          </select>}{" "}
          <Button size="small" disabled={busy} aria-label={`移除共享绑定 ${label}`}
            onClick={() => setSlots(rows => rows.filter((_, i) => i !== index))}>移除</Button>
        </li>;
      })}
    </ul>
    <Space>
      <Button disabled={busy} onClick={onClosed}>取消编辑绑定</Button>
      <Button type="primary" loading={busy} disabled={!ready} onClick={() => void review()}>预览绑定变更</Button>
    </Space>
  </section>;
}
