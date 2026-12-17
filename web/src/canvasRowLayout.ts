import type { Block } from "./types";

export const ROW_GAP = 18;
export const ROW_CHROME = 10; // 4 px padding + 1 px border on each side
const SAMPLE_CHROME = 22; // .block-sample: 10 px padding + 1 px border per side
export const MIN_RATIO = .1;
export const NO_ROOM = "并排空间不足，请在横线处另起一行";

const units = (value: unknown) => Array.from(String(value ?? ""))
  .reduce((sum, ch) => sum + ((ch.codePointAt(0) ?? 0) > 0x2e80 ? 2 : 1), 0);
const columnFloor = (label: unknown) => Math.max(64, Math.min(142, 32 + units(label) * 7));

/** View-only hints based on visible columns and a small slice of their rendered data source. */
export function readableCanvasWidth({ type, config, data }: Block): number {
  if (type === "chart") return ["pie", "donut", "ring"].includes(String(config.chart_type)) ? 240 : 320;
  if (["text", "template", "summary", "findings", "catalog"].includes(type)) return 200;
  if (["matrix", "pairs", "pairs_long"].includes(type)) return 260;
  if (type !== "table") return 140;
  const rowSource = data?.[String(config.rows ?? "items")] ?? data?.items ?? data?.rows;
  const sample: unknown[] = Array.isArray(rowSource) ? rowSource.slice(0, 24) : [];
  const first = sample.find(value => value && typeof value === "object" && !Array.isArray(value));
  const declared = Array.isArray(config.columns) && config.columns.length ? config.columns : null;
  const columns = declared
    ? declared.filter(col => col && typeof col.key === "string" && !col.header_hidden)
    : Object.keys(first ?? {}).map(key => ({ key, label: key }));
  const floor = columns.reduce((sum, column) => {
    const heading = column.title ?? column.label ?? column.key;
    let widest = columnFloor(heading);
    for (const row of sample) {
      if (!row || typeof row !== "object") continue;
      const value = (row as Record<string, unknown>)[column.key];
      if (typeof value === "number" || typeof value === "string" && /^[-+−]?(?:\d[\d,.，-]*)(?:[%％元万])?$/.test(value.trim())) {
        widest = Math.max(widest, Math.min(320, 32 + units(value) * 7));
      }
    }
    const widthCm = Number(column.width_cm);
    return sum + (widthCm > 0 && Number.isFinite(widthCm) ? Math.max(widest, widthCm * 96 / 2.54) : widest);
  }, 0);
  return Math.max(140, Math.ceil(floor));
}

export function minimumRowWidth(minima: readonly number[]): number {
  return minima.reduce((sum, width) => sum + width, 0) + ROW_GAP * Math.max(0, minima.length - 1);
}

export function canPlaceBeside(minima: readonly number[], available: number): boolean {
  return minimumRowWidth(minima) <= available + .1;
}

/** Keep children in place in the DOM. Only widths change; a transient wrap never changes saved weights. */
export function packCanvasRow(minima: readonly number[], weights: readonly number[], available: number) {
  const widths: number[] = [];
  let lines = 0;
  let spare = 0;
  for (let start = 0; start < minima.length;) {
    let end = start + 1;
    let used = minima[start];
    while (end < minima.length && used + ROW_GAP + minima[end] <= available + .1) {
      used += ROW_GAP + minima[end++];
    }
    if (end === minima.length - 1 && end - start >= 3 && minima[end-1] + minima[end] + ROW_GAP <= available) {
      end--;
    }
    if (start === 0 && end === minima.length) spare = Math.max(0, available - used);
    let remaining = Math.max(0, available - ROW_GAP * (end - start - 1));
    let active = Array.from({length:end-start}, (_, i) => start + i);
    while (active.length) {
      const step = remaining / active.reduce((sum, i) => sum + weights[i], 0);
      const fixed = active.filter(i => weights[i] * step < minima[i]);
      if (!fixed.length) {
        for (const i of active) widths[i] = weights[i] * step;
        break;
      }
      for (const i of fixed) {
        widths[i] = Math.min(available, minima[i]);
        remaining -= widths[i];
      }
      active = active.filter(i => !fixed.includes(i));
    }
    lines++;
    start = end;
  }
  return { widths, lines, spare };
}

export function resizeCanvasRow(weights: readonly number[], index: number, delta: number, minima: readonly number[], available: number) {
  const {widths, spare} = packCanvasRow(minima, weights, available);
  const result = [...weights];
  if (spare <= 0 || !Number.isFinite(delta)) return {result, limited:false};
  const accepted = Math.min(widths[index+1] - minima[index+1], Math.max(minima[index] - widths[index], delta));
  if (Math.abs(accepted) < 1e-7) return {result, limited: delta !== 0};
  widths[index] += accepted;
  widths[index+1] -= accepted;
  const scale = Math.max(weights.reduce((a,b) => a+b,0) / widths.reduce((a,b) => a+b,0), MIN_RATIO / Math.min(...widths));
  return {result: widths.map(w => w * scale), limited: Math.abs(delta - accepted) > 1e-7};
}

export function rowContentWidth(el: HTMLElement): number {
  const style = getComputedStyle(el);
  const px = (value: string) => parseFloat(value) || 0;
  const padding = px(style.paddingLeft) + px(style.paddingRight);
  const border = px(style.borderLeftWidth) + px(style.borderRightWidth);
  const specified = parseFloat(style.width);
  const content = Number.isFinite(specified)
    ? specified - (style.boxSizing === "border-box" ? padding + border : 0)
    : el.clientWidth - padding;
  // clientWidth rounds up. Leave a subpixel for per-track browser rounding so
  // the last cell on a planned line never spills onto an extra flex line.
  return Math.max(0, content - .25);
}

export function canvasRowElement(target: HTMLElement) {
  return target.querySelector<HTMLElement>(":scope > .block-row-layout, :scope > .block-sample > .block-row-layout");
}

export function hasRoomForDrop(target: HTMLElement, sourceWidth: number, sameRow = false, sourceSample = false): boolean {
  if (sameRow) return true;
  const row = canvasRowElement(target);
  const sample = target.querySelector<HTMLElement>(":scope > .block-sample");
  const widths = row
    ? Array.from(row.querySelectorAll<HTMLElement>(":scope > .block-row-cell"), cell => Number(cell.dataset.readableWidth))
    : [Number(target.dataset.readableWidth)];
  if (!widths.length || ![...widths, sourceWidth].every(n => Number.isFinite(n) && n > 0)) return false;
  const available = row ? rowContentWidth(row) : rowContentWidth(sample ?? target) - ROW_CHROME;
  return canPlaceBeside([...widths, sourceWidth], available - (sourceSample && !sample ? SAMPLE_CHROME : 0));
}
