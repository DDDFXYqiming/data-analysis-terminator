export const COLUMN_KEY_LABELS: Record<string, string> = {
  key: "名称",
  name: "名称",
  label: "名称",
  count: "数量",
  doc_count: "数量",
  total: "合计",
  value: "数值",
  share_pct: "占比(%)",
  share_hit_pct: "占已识别主题(%)",
  mom_pct: "环比(%)",
  month: "月份",
  rank: "排名",
};

export function columnLabelFor(key: string, fallback?: string): string {
  const trimmed = key.trim();
  if (!Object.prototype.hasOwnProperty.call(COLUMN_KEY_LABELS, trimmed)) return fallback ?? trimmed;
  return COLUMN_KEY_LABELS[trimmed] ?? fallback ?? trimmed;
}

const ROW_LABELS = new Map([
  ["series_rows", "分组逐期明细"], ["group_summary_rows", "分组汇总"],
  ["points", "趋势数据点"], ["buckets", "分组统计"],
  ["items", "明细项"], ["rows", "数据行"],
]);

export function rowLabelFor(key: string): string {
  return ROW_LABELS.get(key) ?? key;
}

export function mappingLabels(keys: string[], module?: string): Map<string, string> {
  const labels = new Map<string, string>();
  const counts = new Map<string, number>();
  for (const key of new Set(keys)) {
    const timeAxis = module === "date_histogram" && (key === "key" || key === "key_as_string");
    const name = timeAxis ? "时间" : columnLabelFor(key);
    labels.set(key, name);
    counts.set(name, (counts.get(name) ?? 0) + 1);
  }
  for (const [key, name] of labels) {
    if (counts.get(name)! > 1 && key !== name) labels.set(key, `${name}（${key}）`);
  }
  return labels;
}

export function tableColumnName(column: { label?: unknown; key: string }, index: number): string {
  const name = String(column.label ?? "").trim() || column.key.trim();
  return `第 ${index + 1} 列` + (name ? ` · ${name}` : "");
}
