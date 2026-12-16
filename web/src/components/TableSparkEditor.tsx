import { Select, Switch } from "antd";
import type { Sparkline } from "../tableSparklines";

export function TableSparkEditor({ name, fields, rule, update }: {
  name: string;
  fields: string[];
  rule: Sparkline | null;
  update: (value: Sparkline | undefined) => void;
}) {
  return <fieldset className="ins-cell-mark">
    <legend>迷你趋势</legend>
    <Select mode="multiple" size="small" aria-label={`趋势字段 ${name}`} value={rule?.fields ?? []}
      placeholder="按时间先后选择字段" options={[...new Set([...fields, ...(rule?.fields ?? [])])].map(v => ({ value: v, label: v }))}
      maxCount={12} onChange={(selected: string[]) => update(selected.length
        ? { ...rule, scale: rule?.scale ?? "column", fields: selected } : undefined)} />
    {rule && <>
      <small>按勾选顺序对应各期，缺值保持断点。最多 12 期，不单独请求数据。</small>
      <Select size="small" aria-label={`趋势刻度 ${name}`} value={rule.scale}
        onChange={(scale: Sparkline["scale"]) => update({ ...rule, scale })}
        options={[
          { value: "column", label: "展示行共用刻度" },
          { value: "row", label: "逐行刻度，只比较形状" },
        ]} />
      <label className="ins-cell-mark-row">按此列末值降序
        <Switch size="small" aria-label={`趋势末值排序 ${name}`} checked={rule.order === "latest_desc"}
          onChange={checked => update({ ...rule, order: checked ? "latest_desc" : undefined })} />
      </label>
    </>}
  </fieldset>;
}
