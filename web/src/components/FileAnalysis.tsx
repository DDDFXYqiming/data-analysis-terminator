import type { AnalysisSetup, ProfileField } from "../api";
import "./FileAnalysis.css";

export type AnalysisDraft = {
  amount?: string;
  amountLabel?: string;
  unit?: string;
  distinct?: string;
  distinctLabel?: string;
  time?: string;
  group?: string;
  groupLabel?: string;
  filter?: string;
  value?: string;
  identity?: string;
  extraKeys?: string[];
  zone?: string;
};

export function analysisParams(draft: AnalysisDraft): AnalysisSetup {
  return {
    amount_field: draft.amount || undefined,
    amount_label: draft.amountLabel?.trim() || (draft.amount ? draft.amount + "合计" : "合计"),
    unit: draft.unit?.trim() || "",
    distinct_field: draft.distinct || undefined,
    distinct_label: draft.distinctLabel?.trim() || (draft.distinct ? draft.distinct + "去重数" : "去重数"),
    time_field: draft.time || undefined,
    group_label: draft.groupLabel?.trim() || undefined,
    timezone: draft.zone || "+08:00",
    filters: draft.filter ? [{ field: draft.filter, op: "eq", value: draft.value }] : [],
    identity_fields: draft.identity ? [draft.identity, ...(draft.extraKeys || []).filter(k => k !== draft.identity)] : [],
  };
}

function choices(fields: ProfileField[]) {
  const text = fields.filter(f => ["string", "keyword"].includes(f.type));
  const id = fields.filter(f => ["string", "keyword", "integer"].includes(f.type));
  return {
    amount: fields.filter(f => ["number", "integer", "float"].includes(f.type)),
    distinct: id, group: text, identity: id, filter: text,
    time: fields.filter(f => ["datetime", "date"].includes(f.type)),
  };
}

export function keepSelections(draft: AnalysisDraft, fields: ProfileField[]) {
  const next = { ...draft };
  const pool = choices(fields);
  for (const k of Object.keys(pool) as (keyof typeof pool)[]) {
    if (next[k] && !pool[k].some(field => field.name === next[k])) delete next[k];
  }
  next.extraKeys = next.identity ? next.extraKeys?.filter(k => k !== next.identity && pool.identity.some(f => f.name === k)) : undefined;
  if (!next.filter) delete next.value;
  return next;
}

export function FileAnalysis({ fields, draft, change, disabled }: {
  fields: ProfileField[];
  draft: AnalysisDraft;
  change: (value: AnalysisDraft) => void;
  disabled: boolean;
}) {
  const pool = choices(fields);
  const select = (key: keyof typeof pool, label: string, empty: string) => (
    <label>
      <span>{label}</span>
      <select aria-label={label} disabled={disabled || !pool[key].length} value={draft[key] || ""}
        onChange={e => change({ ...draft, [key]: e.target.value, ...(key === "identity" ? { extraKeys: [] } : {}), ...(key === "filter" ? { value: "" } : {}) })}>
        <option value="">{pool[key].length ? "不使用" : empty}</option>
        {pool[key].map(f => <option key={f.name} value={f.name}>{f.name}</option>)}
      </select>
    </label>
  );
  const input = (key: keyof AnalysisDraft, label: string, placeholder: string, enabled: boolean, max = 40) => (
    <label>
      <span>{label}</span>
      <input aria-label={label} disabled={disabled || !enabled} value={draft[key] || ""}
        placeholder={placeholder} maxLength={max} onChange={e => change({ ...draft, [key]: e.target.value })} />
    </label>
  );
  return (
    <div className="file-analysis">
      <h4>这份报告要统计什么</h4>
      <p>默认统计记录数。选好字段后，会同时生成正文、图表和 Excel 台账。</p>
      <div className="file-analysis-grid">
        {select("amount", "求和与均值", "需要数值列")}
        {input("amountLabel", "合计列名称", "如销售额", !!draft.amount)}
        {input("unit", "单位", "如元", !!draft.amount, 16)}
        {select("distinct", "去重计数", "需要文本或整数列")}
        {input("distinctLabel", "去重列名称", "如订单数", !!draft.distinct)}
        {select("identity", "明细行唯一标识（可选）", "需要文本或整数列")}
        {select("group", "分组排行", "需要文本列")}
        {input("groupLabel", "分组列名称", "如门店", !!draft.group)}
        {select("time", "月度趋势", "需要日期列")}
        {select("filter", "筛选字段", "需要文本列")}
        {input("value", "仅统计等于", "填写原始值", !!draft.filter, 255)}
        <label>
          <span>统计时区</span>
          <select aria-label="统计时区" disabled={disabled} value={draft.zone || "+08:00"}
            onChange={e => change({ ...draft, zone: e.target.value })}>
            <option value="+08:00">UTC+08:00</option>
            <option value="UTC">UTC</option>
          </select>
        </label>
      </div>
      {draft.amount && <p>按明细行求和。金额空白不计入均值，零元计入。如果整单金额在多行重复，请先拆分。</p>}
      {draft.identity && <details>
        <summary>组合标识 · {[draft.identity, ...(draft.extraKeys || [])].join(" + ")}</summary>
        <p>一单多行时可加选行号。组合必须逐行唯一，带前导零的编号请选择文本类型。</p>
        {pool.identity.filter(f => f.name !== draft.identity).map(({ name }) => {
          const keys = draft.extraKeys || [];
          return <label key={name}><input type="checkbox" checked={keys.includes(name)}
            disabled={disabled || (keys.length >= 7 && !keys.includes(name))}
            onChange={e => change({ ...draft, extraKeys: e.target.checked ? [...keys, name] : keys.filter(k => k !== name) })} /> {name} </label>;
        })}
      </details>}
      {draft.filter && !draft.value?.trim() && <p role="status">填写筛选值，或将筛选字段设为「不使用」。</p>}
    </div>
  );
}
