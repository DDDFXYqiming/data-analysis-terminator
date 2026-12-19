import { Button, InputNumber, Select } from "antd";
import type { PoolField } from "../useProfile";

type Kind = "terms" | "date_histogram" | "stats" | "percentiles";
type Layer = { type?: string; field?: string; size?: number; calendar_interval?: string; percents?: number[] };
type Draft = Record<string, unknown>;
const levels = ["sub_agg", "sub2_agg"] as const;
const headings = ["第一层子统计", "第二层子统计"];
const labels: Record<Kind, string> = {
  terms: "按字段分类", date_histogram: "按日期分段", stats: "数值统计", percentiles: "数值分位",
};
const cycles = [["minute", "分钟"], ["hour", "小时"], ["day", "天"], ["week", "周"], ["month", "月"],
  ["quarter", "季度"], ["year", "年"]];
const numeric = new Set(["integer", "number", "float", "double", "long", "short", "byte", "half_float", "scaled_float"]);
const allowed = (type?: string): type is Kind => Object.keys(labels).includes(type ?? "");

function compatible(kind: Kind, field: PoolField) {
  if (kind === "date_histogram") return ["date", "datetime"].includes(field.type);
  if (kind === "stats" || kind === "percentiles") return numeric.has(field.type);
  return !["date", "datetime", "text"].includes(field.type);
}

export function nestedMetricProblem(draft: Draft, seed: Draft, editing: boolean) {
  if (!draft.sub_agg) return editing ? "" : "请选择第一层子统计";
  for (const key of levels) {
    const value = draft[key] as Layer | undefined;
    if (!value || JSON.stringify(value) === JSON.stringify(seed[key]) || !allowed(value.type)) continue;
    if (!value.field) return "请为已更改的子统计选择字段";
    if (value.type === "terms" && value.size !== undefined &&
        (!Number.isInteger(value.size) || value.size < 1 || value.size > 1000)) return "子分类条数须为 1–1000 的整数";
    const points = value.percents;
    if (value.type === "percentiles" && points !== undefined &&
        (!points.length || points.length > 20 || points.some(n => !Number.isFinite(n) || n < 0 || n > 100) ||
          new Set(points).size !== points.length)) return "分位点须为 1–20 个不重复的 0 至 100 数字";
  }
  return "";
}

export function NestedMetricFields({ draft, seed, fields, disabled, local, change }: {
  draft: Draft; seed: Draft; fields: PoolField[]; disabled: boolean; local: boolean; change: (next: Draft) => void;
}) {
  const later = (draft.sub_agg as Layer | undefined)?.type;
  const set = (key: typeof levels[number], layer?: Layer) => change({
    ...draft, [key]: layer,
    ...(key === "sub_agg" && !seed.sub2_agg && layer?.type !== "terms" && layer?.type !== "date_histogram"
      ? {sub2_agg: undefined} : {}),
  });
  return <fieldset className="measure-options">
    <legend>原指标的子统计</legend>
    <p className="metric-note">保留已有结果名称、附加筛选与自定义规则。已绑定的表格或发现无需重建。</p>
    {draft.base_filter ? <p className="metric-note">当前保留旧版附加筛选。</p> : null}
    {levels.map((key, i) => {
      const layer = draft[key] as Layer | undefined;
      const saved = seed[key] as Layer | undefined;
      const label = headings[i];
      const available = !i || !!saved || !local && (later === "terms" || later === "date_histogram");
      if (!available) return null;
      if (layer && !allowed(layer.type)) return <section key={key} aria-label={label}>
        <h4>{label} · 已保留旧版{layer.type === "filter" ? "筛选" : "自定义"}规则</h4>
        <p className="metric-note">仍按原规则试跑。此处不改高级规则，其他字段照常可编辑。</p>
      </section>;
      if (i && !layer) return <Button key={key} size="small" disabled={disabled}
        onClick={() => set(key, { type: "terms", size: 10 })}>增加第二层子统计</Button>;
      const type = allowed(layer?.type) ? layer.type : "terms";
      const candidates = fields.filter(field => compatible(type, field));
      const options = [...candidates.map(field => ({ value: field.name, label: field.alias ? `${field.alias}（${field.name}）` : field.name }))];
      if (layer?.field && !options.some(option => option.value === layer.field)) options.unshift({ value: layer.field, label: `${layer.field}（原字段）` });
      return <section key={key} aria-label={label}>
        <h4>{label}{saved ? ` · ${labels[type]}` : ""}</h4>
        {!saved && <label>子统计类型
          <Select size="small" aria-label={`${label}类型`} disabled={disabled} value={type}
            options={Object.entries(labels).filter(([value]) => !local || value === "terms")
              .map(([value, name]) => ({value, label:name}))}
            onChange={kind => set(key, { type: kind, ...(kind === "terms" ? {size: 10} : {}) })} />
        </label>}
        <label>字段
          <Select size="small" aria-label={`${label}字段`} disabled={disabled} showSearch={{optionFilterProp: "label"}}
            options={options} value={layer?.field} placeholder="从字段池选择" style={{width: "100%"}}
            onChange={field => set(key, {...layer, type, field})} />
        </label>
        {type === "terms" && <label>分类上限
          <InputNumber size="small" aria-label={`${label}分类上限`} value={layer?.size ?? 50}
            min={1} max={1000} precision={0} disabled={disabled}
            onChange={size => { if (size !== null) set(key, {...layer, type, size}); }} />
        </label>}
        {type === "date_histogram" && <label>时间周期
          <Select size="small" aria-label={`${label}时间周期`} disabled={disabled} value={layer?.calendar_interval ?? "month"}
            options={cycles.map(([value, name]) => ({value, label:name}))}
            onChange={calendar_interval => set(key, {...layer,type,calendar_interval})} />
        </label>}
        {type === "percentiles" && <label>分位点
          <Select size="small" aria-label={`${label}分位点`} mode="tags" disabled={disabled} tokenSeparators={[",", "，", "、"]}
            value={(layer?.percents ?? [50, 90, 95]).map(String)} style={{width: "100%"}}
            onChange={values => set(key, {...layer,type,percents:values.map(Number)})} />
        </label>}
        {i > 0 && !saved && <Button size="small" disabled={disabled} onClick={() => set(key)}>撤回新增子统计</Button>}
      </section>;
    })}
  </fieldset>;
}
