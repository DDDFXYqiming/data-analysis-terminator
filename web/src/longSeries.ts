import { chartCell, chartNumber, type Row } from "./chartData.ts";

const name = (v: unknown) => typeof v === "string" || (typeof v === "number" && Number.isFinite(v)) ? String(v).trim() : "";

// Order ISO dates and unpadded periods such as 2 月 / 10 月 alike, independently of host locale.
function compare(a: string, b: string) {
  const natural = (s: string) => s.replace(/[0-9]+/g, (n) => n.padStart(20, "0"));
  const x = natural(a), y = natural(b);
  return x === y ? (a < b ? -1 : a > b ? 1 : 0) : x < y ? -1 : 1;
}

export function seriesNames(rows: Row[], field: string) {
  return [...new Set(rows.map((row) => name(chartCell(row, field))).filter(Boolean))].sort(compare);
}

/** Long-form chart contract, mirrored in render/long_series.py. Missing cells never become zero. */
export function longSeries(rows: Row[], label: string, field: string, value: string,
  line: boolean, limit: number, order?: string, sortSeries?: string) {
  const buckets = new Map<string, Map<string, number>>();
  const names = new Set<string>();
  for (const row of rows) {
    const x = name(chartCell(row, label)), key = name(chartCell(row, field));
    if (!x || !key) continue;
    names.add(key);
    const bucket = buckets.get(x) ?? new Map<string, number>();
    buckets.set(x, bucket);
    const n = chartNumber(chartCell(row, value));
    if (n !== null) bucket.set(key, (bucket.get(key) ?? 0) + n);
  }
  const groups = [...names].sort(compare);
  let labels = [...buckets.keys()];
  if (line) {
    labels.sort(compare);
    if (limit > 0) labels = labels.slice(-limit);
  } else {
    if (order === "asc" || order === "desc") {
      const score = (b: Map<string, number>) => sortSeries ? b.get(sortSeries)
        : b.size ? [...b.values()].reduce((a, n) => a + n, 0) : undefined;
      const scores = new Map(labels.map((k) => [k, score(buckets.get(k)!)]));
      labels.sort((a, b) => {
        const x = scores.get(a), y = scores.get(b);
        if (x === undefined || y === undefined) return Number(x === undefined) - Number(y === undefined);
        return order === "asc" ? x - y : y - x;
      });
    }
    if (limit > 0) labels = labels.slice(0, limit);
  }
  const problem = groups.length > 12 ? "系列超过 12 个，请缩小范围或更换系列字段"
    : labels.length > 100 ? "类别超过 100 个，请设置展示上限"
    : !line && order && sortSeries && !names.has(sortSeries) ? "排序系列已不存在，请重新选择"
    : !labels.length ? "请检查标签和系列字段，当前没有可用分组" : "";
  const values = problem ? [] : groups.map((key) => labels.map((x) => buckets.get(x)!.get(key) ?? null));
  return { labels, groups, values, problem };
}
