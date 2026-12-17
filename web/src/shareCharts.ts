import { chartCell, chartNumber, isRow, type Row } from "./chartData.ts";

const name = (x: unknown) => typeof x === "string" || typeof x === "number" ? String(x).trim() : "";
const positive = (x: unknown) => (chartNumber(x) ?? 0) > 0;
export const hasPartialRows = (data: Row, n: number) =>
  data.truncated === true || data.complete === false ||
  positive(data.sum_other_doc_count) || positive(data.doc_count_error_upper_bound) ||
  positive(chartCell(data, "_preview_coverage.other")) || positive(chartCell(data, "_preview_coverage.error")) ||
  (chartNumber(data.total_rows) ?? n) > n;

export const shareNum = (n: number) => n.toLocaleString("en-US", { maximumFractionDigits: 2 });
export type Part = { name: string; amount: number; share: number; rest?: boolean };

export function stackShares(data: Row, rows: Row[], label: string, group: string, value: string, limit: number) {
  const groups = new Set<string>();
  const byLabel = new Map<string, { values: Map<string, number>; bad: boolean }>();
  for (const row of rows) {
    const key = name(chartCell(row, label));
    if (!key || !group) continue;
    const cell = chartCell(row, group);
    const pairs: [unknown, unknown][] = Array.isArray(cell)
      ? cell.filter(isRow).map(p => [p.key, p.count]) : [[cell, chartCell(row, value)]];
    const entry = byLabel.get(key) ?? { values: new Map<string, number>(), bad: false };
    byLabel.set(key, entry);
    for (const [g, v] of pairs) {
      const id = name(g), raw = chartNumber(v);
      if (!id || raw === null || raw < 0) {
        entry.bad = true;
        continue;
      }
      groups.add(id);
      entry.values.set(id, (entry.values.get(id) ?? 0) + raw);
    }
  }
  const items = Array.from(byLabel, ([label, { values, bad }]) => {
    const total = Array.from(values.values()).reduce((a, b) => a + b, 0);
    const problem = bad || !Number.isFinite(total) ? "有负值、缺值或无效数值，不适用" : total === 0 ? "无基数" : "";
    return { label, values, total, problem };
  });
  const selected = limit > 0 ? items.slice(0, limit) : items;
  const nestedPartial = Array.isArray(data.buckets) && data.buckets.filter(isRow).some(bucket => {
    const nested = chartCell(bucket, group);
    return isRow(nested) && hasPartialRows(nested, Array.isArray(nested.buckets) ? nested.buckets.length : 0);
  });
  return { groups: [...groups].sort(), items: selected, limited: items.length > selected.length,
    partial: hasPartialRows(data, rows.length) || nestedPartial };
}

export function donutShares(data: Row, rows: Row[], label: string, value: string, limit: number,
  shares: boolean, complete: boolean, totalField: string) {
  const byName = new Map<string, number>();
  for (const row of rows) {
    const key = name(chartCell(row, label)), n = chartNumber(chartCell(row, value));
    if (!key || n === null || n < 0) return { problem: "含负值、缺值或无效分类，无法绘环", items: [] as Part[], center: null, partial: true };
    byName.set(key, (byName.get(key) ?? 0) + n);
  }
  const all = Array.from(byName).sort((a, b) => b[1] - a[1]).filter(x => x[1] > 0);
  const sum = all.reduce((a, p) => a + p[1], 0);
  if (!sum || !Number.isFinite(sum)) return { problem: "暂无正数，无法计算占比", items: [] as Part[], center: null, partial: false };
  const explicit = totalField ? chartNumber(chartCell(data, totalField)) : null;
  const center = shares ? null : totalField ? explicit : complete && !hasPartialRows(data, rows.length) ? sum : null;
  const denom = shares ? 100 : center ?? sum;
  const tolerance = shares ? Math.max(.01, all.length * .005) : 1e-8;
  if (denom <= 0 || sum > denom + tolerance) return { problem: "分项超过所用全量，请核对口径", items: [] as Part[], center: null, partial: true };
  const shown = limit > 0 ? all.slice(0, limit) : all;
  const items: Part[] = shown.map(([name, amount]) => ({ name, amount, share: amount / denom * 100 }));
  const rest = denom - shown.reduce((a, b) => a + b[1], 0);
  if (rest > tolerance) {
    let restName = "其余";
    for (let i = 1; byName.has(restName); i++) restName = i === 1 ? "其余（未展示）" : `其余（未展示 ${i}）`;
    items.push({ name: restName, amount: rest, share: rest / denom * 100, rest: true });
  }
  return { problem: "", items, center, partial: !shares && center === null };
}
