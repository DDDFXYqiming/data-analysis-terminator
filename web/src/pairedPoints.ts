import { chartCell, chartNumber, type Row } from "./chartData.ts";

export type Point = { x: number; y: number; name: string; group: string; size: number | null; overlap: number };
const text = (v: unknown) => typeof v === "string" || typeof v === "number" ? String(v).trim() : "";

export function pairedPoints(rows: Row[], cfg: Record<string, unknown>) {
  const xKey = text(cfg.scatter_x), yKey = text(cfg.scatter_y);
  const groupKey = text(cfg.scatter_group), idKey = text(cfg.scatter_id), sizeKey = text(cfg.scatter_size);
  let rejected = 0;
  const points: Point[] = [];
  const repeats = new Map<string, number>();
  for (const row of rows) {
    const x = chartNumber(chartCell(row, xKey)), y = chartNumber(chartCell(row, yKey));
    if (x === null || y === null) { rejected++; continue; }
    points.push({ x, y, name: idKey ? text(chartCell(row, idKey)) : "",
      group: groupKey ? text(chartCell(row, groupKey)) || "未分组" : "样本",
      size: sizeKey ? chartNumber(chartCell(row, sizeKey)) : null, overlap: 1 });
    const key = JSON.stringify([x, y]);
    repeats.set(key, (repeats.get(key) ?? 0) + 1);
  }
  const limit = Math.min(2000, Math.max(1, Math.trunc(chartNumber(cfg.limit) || 2000)));
  const shown = points.slice(0, limit);
  for (const p of shown) p.overlap = repeats.get(JSON.stringify([p.x, p.y])) ?? 1;
  const maximum = points.reduce((max, p) => Math.max(max, p.size ?? 0), 0);
  const explicit = chartNumber(cfg.scatter_size_cap) ?? 0;
  const scale = explicit > 0 && maximum > explicit ? explicit : maximum;
  const clipped = scale > 0 ? shown.filter(p => (p.size ?? 0) > scale).length : 0;
  return { shown, accepted: points.length, rejected, partial: shown.length < points.length,
    sized: Boolean(sizeKey), scale, clipped };
}

export function bubbleDiameter(value: number | null, scale: number): number {
  if (value === null || value <= 0 || scale <= 0) return 7;
  return Math.max(1.5, 36 * Math.sqrt(Math.min(value, scale) / scale));
}
