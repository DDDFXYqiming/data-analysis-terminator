import { chartCell, chartNumber, chartRows, chartRowsKey, isRow } from "./chartData.ts";
import type { Block } from "./types";

export type MarkBinding = [string, string, string, string];
type PointNote = { label: string; note: string };
export const MARK_LIMIT = 3;
const axesText = (value: unknown, length = 36, editing = false): string => typeof value === "string"
  ? (editing ? value : value.replace(/\s+/g, " ").trim()).slice(0, length) : "";

export function markBinding(block: Block): MarkBinding | null {
  const cfg = block.config, options = isRow(cfg.chart_options) ? cfg.chart_options : {};
  const values = [...new Set((Array.isArray(cfg.value) ? cfg.value : [cfg.value])
    .map(value => String(value ?? "").trim()).filter(Boolean))];
  if (!["bar", "barh", "line"].includes(String(cfg.chart_type ?? "bar")) ||
      cfg.group || options.series_field || options.numerator || values.length > 1) return null;
  return [block.metric, chartRowsKey(block.data, cfg.rows), String(cfg.label ?? "key"), values[0] ?? "count"];
}

export function chartAxes(value: unknown, editing = false) {
  const axes = isRow(value) ? value : {};
  return { category: axesText(axes.category, 36, editing), value: axesText(axes.value, 36, editing), unit: axesText(axes.unit, 12, editing) };
}

export function chartMarks(value: unknown, binding: MarkBinding | null, editing = false): PointNote[] {
  if (!binding || !isRow(value)) return [];
  const savedBinding = value.binding;
  if (!Array.isArray(savedBinding) || savedBinding.length !== binding.length || !binding.every((part, i) => savedBinding[i] === part) ||
      !Array.isArray(value.points)) return [];
  const notes = new Map<string, PointNote>();
  for (const point of value.points) {
    if (!isRow(point) || typeof point.label !== "string" || !point.label.trim() || point.label.length > 180) continue;
    if (!notes.has(point.label)) notes.set(point.label, { label: point.label, note: axesText(point.note, 48, editing) });
    if (notes.size >= MARK_LIMIT) break;
  }
  return [...notes.values()];
}

export function annotationLabels(block: Block, binding: MarkBinding): string[] {
  if (block.sample || !block.data) return [];
  const [, rowKey, labelKey, valueKey] = binding;
  const options = isRow(block.config.chart_options) ? block.config.chart_options : {};
  const order = options.value_order;
  const ordered = order === "asc" || order === "desc";
  const limit = Number(block.config.limit);
  const rows = chartRows(block.data, rowKey);
  const totals = new Map<string, number>();
  for (const row of !ordered && limit > 0 ? rows.slice(0, limit) : rows) {
    const label = chartCell(row, labelKey), value = chartNumber(chartCell(row, valueKey));
    if ((typeof label !== "string" && typeof label !== "number") || !String(label).trim() || value === null) continue;
    const key = String(label);
    totals.set(key, (totals.get(key) ?? 0) + value);
  }
  const pairs = [...totals];
  if (ordered) pairs.sort((a, b) => order === "asc" ? a[1] - b[1] : b[1] - a[1]);
  return (ordered && limit > 0 ? pairs.slice(0, limit) : pairs)
    .filter(([, value]) => Number.isFinite(value)).map(([label]) => label);
}
