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

type FacetBinding = [string, string, string, string, string];
type FacetPoint = PointNote & {series: string};
type FacetSeries = {labels:string[]; groups:string[]; values:(number|null)[][]; problem:string};

export function facetBinding(block: Block, series: string): FacetBinding | null {
  const cfg = block.config, opts = isRow(cfg.chart_options) ? cfg.chart_options : {};
  const fields = Array.isArray(cfg.value) ? cfg.value : [cfg.value ?? "count"];
  if (cfg.chart_type !== "line" || opts.line_layout !== "facet" || !series || fields.length !== 1) return null;
  const label = String(cfg.label ?? "key"), value = String(fields[0]);
  return series === label || series === value ? null : [block.metric, chartRowsKey(block.data, cfg.rows), label, value, series];
}

export const facetPointKey = ({series,label}: Pick<FacetPoint,"series"|"label">) => JSON.stringify([series,label]);
const facetKey = (v: unknown) => typeof v === "string" || typeof v === "number" && Number.isFinite(v) ? String(v).trim() : "";

export function facetPoints(value: unknown, binding: FacetBinding | null, editing = false) {
  const saved = isRow(value) ? value.binding : null;
  if (!binding || !isRow(value) || !Array.isArray(saved) || saved.length !== binding.length ||
      !binding.every((key,i)=>key===saved[i]) || !Array.isArray(value.points)) return {points:[] as FacetPoint[], changeField:""};
  const points = new Map<string, FacetPoint>();
  for (const row of value.points) {
    if (!isRow(row) || typeof row.label !== "string" || typeof row.series !== "string" ||
        !row.label.trim() || !row.series.trim() || row.label.length > 180 || row.series.length > 180) continue;
    const point = {label:row.label,series:row.series,note:axesText(row.note,48,editing)};
    if (!points.has(facetPointKey(point))) points.set(facetPointKey(point),point);
    if (points.size === MARK_LIMIT) break;
  }
  return {points:[...points.values()], changeField:typeof value.change_field==="string" ? value.change_field : ""};
}

export function facetPointChoices(plot: FacetSeries | null) {
  if (!plot || plot.problem) return [];
  return plot.groups.flatMap((series,i)=>plot.labels.flatMap((label,j)=>
    Number.isFinite(plot.values[i]?.[j]) && label.length <=180 && series.length <=180 ? [{series,label,note:""}] : []));
}

export function placedFacetPoints(block: Block, binding: FacetBinding | null, plot: FacetSeries) {
  if (block.sample || !binding || plot.problem) return [];
  const {points,changeField}=facetPoints(block.config.chart_annotation,binding);
  const rows = changeField ? chartRows(block.data,binding[1]) : [];
  const source = new Map(points.map(point=>[facetPointKey(point),[] as unknown[]]));
  for (const r of rows) {
    const key=facetPointKey({series:facetKey(chartCell(r,binding[4])),label:facetKey(chartCell(r,binding[2]))});
    const vals=source.get(key);
    if (vals && vals.length < 2) vals.push(chartCell(r,changeField));
  }
  return points.flatMap((p,num)=>{
    const i=plot.labels.indexOf(p.label), g=plot.groups.indexOf(p.series);
    const value=plot.values[g]?.[i];
    if (i<0 || value==null || !Number.isFinite(value)) return [];
    const previous=plot.values[g]?.[i-1], supplied=source.get(facetPointKey(p));
    const change=changeField && previous!=null && Number.isFinite(previous) && previous>0 && supplied?.length===1
      ? chartNumber(supplied[0]) : null;
    return [{...p,i,value,number:num+1,change,hasChange:!!changeField}];
  });
}
