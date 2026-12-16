import { chartNumber, isRow } from "./chartData.ts";

export type BarRange = { min: number; max: number };

export function barNumber(value: unknown) {
  return chartNumber(value);
}

export function fixedBarRange(min: unknown, max: unknown): BarRange | null {
  if (typeof min !== "number" || typeof max !== "number" || !Number.isFinite(min) ||
      !Number.isFinite(max) || min > 0 || max < 0 || min >= max) return null;
  return { min, max };
}

export function barRange(config: unknown, values: unknown[]): BarRange | null {
  if (!isRow(config)) return null;
  if (config.mode === "fixed") return fixedBarRange(config.min, config.max);
  if (config.mode !== "auto") return null;
  let min = 0;
  let max = 0;
  for (const value of values) {
    const n = barNumber(value);
    if (n !== null) {
      min = Math.min(min, n);
      max = Math.max(max, n);
    }
  }
  return { min, max };
}

export function barCell(raw: unknown, range: BarRange | null) {
  const value = barNumber(raw);
  if (value === null || !range) return null;
  const { min, max } = range;
  const scale = Math.max(-min, max) || 1;
  const span = max / scale - min / scale || 1;
  const position = (n: number) => 100 * (n / scale - min / scale) / span;
  const zero = position(0);
  const end = position(Math.min(max, Math.max(min, value)));
  return {
    zero, left: Math.min(zero, end), width: Math.abs(end - zero),
    negative: value < 0,
    overflow: value < min ? "低于下界" : value > max ? "高于上界" : "",
  };
}
