import { chartCell, chartNumber, isRow, type Row } from "./chartData.ts";

export type Sparkline = { fields: string[]; scale: "column" | "row"; order?: "latest_desc" };
export type SparkPoint = [number, number] | null;

export function sparkRule(raw: unknown): Sparkline | null {
  if (!isRow(raw) || (raw.scale !== "column" && raw.scale !== "row") ||
      (raw.order !== undefined && raw.order !== "latest_desc") ||
      !Array.isArray(raw.fields) || raw.fields.length < 1 || raw.fields.length > 12 ||
      !raw.fields.every(f => typeof f === "string" && f.trim()) || new Set(raw.fields).size !== raw.fields.length) return null;
  return raw as unknown as Sparkline;
}

export function sparkColumn(column: Row): Sparkline | null {
  return column.threshold == null && column.data_bar == null && column.cell_mark == null ? sparkRule(column.sparkline) : null;
}

export function sparkValues(row: Row, rule: Sparkline) {
  return rule.fields.map(key => chartNumber(chartCell(row, key)));
}

export function sparkEnds(values: (number | null)[]) {
  const first = values.findIndex(n => n !== null);
  if (first < 0) return null;
  let last = values.length - 1;
  while (values[last] === null) last--;
  return { first, last, firstValue: values[first] as number, lastValue: values[last] as number };
}

export function sparkExtent(series: (number | null)[][]): [number, number] | null {
  let low = Infinity;
  let high = -Infinity;
  for (const values of series) for (const n of values) if (n !== null) {
    low = Math.min(low, n);
    high = Math.max(high, n);
  }
  return low === Infinity ? null : [low, high];
}

export function sparkPoints(values: (number | null)[], extent: [number, number] | null): SparkPoint[] {
  if (!extent) return [];
  const [low, high] = extent;
  const scale = Math.max(Math.abs(low), Math.abs(high)) || 1;
  const span = high / scale - low / scale;
  return values.map((n, i) => n === null ? null : [
    values.length === 1 ? 50 : 4 + 92 * i / (values.length - 1),
    span === 0 ? 12 : 20 - 16 * (n / scale - low / scale) / span,
  ]);
}

export function sparkSegments(points: SparkPoint[]) {
  const segments: [number, number][][] = [];
  let active: [number, number][] = [];
  for (const point of [...points, null]) {
    if (point) active.push(point);
    else if (active.length) {
      segments.push(active);
      active = [];
    }
  }
  return segments;
}

export function sortSparks(rows: Row[], rule: Sparkline | undefined) {
  if (!rule) return rows;
  return rows.map((row, index) => ({ row, index, latest: sparkEnds(sparkValues(row, rule))?.lastValue ?? null }))
    .sort((a, b) => a.latest === b.latest ? a.index - b.index : a.latest === null ? 1 : b.latest === null ? -1 : b.latest - a.latest)
    .map(x => x.row);
}
