import { chartCell, chartNumber, type Row } from "./chartData.ts";

export function lineSeriesField(current: unknown, legacy: unknown) {
  if ([current, legacy].some(value => value != null && typeof value !== "string"))
    return { field: "", problem: "折线系列字段无效，请重新选择" };
  const newer = typeof current === "string" ? current.trim() : "";
  const older = typeof legacy === "string" ? legacy.trim() : "";
  if (newer && older && newer !== older)
    return { field: "", problem: `旧分组字段「${older}」与当前系列字段「${newer}」冲突；请选择正确的系列字段` };
  return { field: newer || older, problem: "" };
}

const name = (v: unknown) => typeof v === "string" || (typeof v === "number" && Number.isFinite(v)) ? String(v).trim() : "";

export function naturalSeriesOrder(a: string, b: string) {
  const natural = (s: string) => s.replace(/[0-9]+/g, (n) => n.padStart(20, "0"));
  const x = natural(a), y = natural(b);
  return x === y ? (a < b ? -1 : a > b ? 1 : 0) : x < y ? -1 : 1;
}

export function seriesNames(rows: Row[], field: string) {
  return [...new Set(rows.map((row) => name(chartCell(row, field))).filter(Boolean))].sort(naturalSeriesOrder);
}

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
  const groups = [...names].sort(naturalSeriesOrder);
  let labels = [...buckets.keys()];
  if (line) {
    labels.sort(naturalSeriesOrder);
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

export function facetMarks(values: (number | null)[], mode: string) {
  const known = values.flatMap((n,i) => n == null ? [] : [{ i, value: n }]);
  if (!known.length) return [];
  if (mode === "extrema") {
    const low = known.reduce((a,b) => b.value < a.value ? b : a);
    const high = known.reduce((a,b) => b.value > a.value ? b : a);
    return (low.i === high.i ? [low] : [low,high]).map(x => ({...x, change: ""}));
  }
  if (mode !== "latest" && mode !== "latest_change") return [];
  const last = known[known.length - 1];
  if (last.i !== values.length-1) return [];
  const prior = values[last.i-1];
  const change = mode !== "latest_change" ? "" : prior == null || prior <= 0 ? "（环比无基数）"
    : `（环比 ${((last.value / prior - 1) * 100).toLocaleString("en-US", {signDisplay: "always", maximumFractionDigits: 1})}%）`;
  return [{...last, change}];
}
