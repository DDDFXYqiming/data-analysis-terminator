import { chartCell, chartNumber, chartRowOptions, type Row } from "./chartData.ts";

export type PeriodValue = [string, number | null];
type CardConfig = { period?: string; value?: string; group_field?: string; group_value?: string;
  current?: string; baseline?: string; trend?: boolean; points?: number; mark_latest?: boolean;
  direction?: string; unit?: string };

export const periodName = (v: unknown): string =>
  typeof v === "string" || (typeof v === "number" && Number.isFinite(v)) ? String(v).trim() : "";

const periodKey = (s: string) => s.replace(/[0-9]+/g, n => n.padStart(20, "0"));
const order = (a: string, b: string) => {
  const x = periodKey(a), y = periodKey(b);
  return x !== y ? (x < y ? -1 : 1) : (a < b ? -1 : a > b ? 1 : 0);
};

export const kpiRowsKey = (data: Row | null, configured: unknown): string =>
  periodName(configured) || chartRowOptions(data)[0] || "rows";

// Fill omitted calendar dates/months only when the entire period field uses
// the same canonical calendar grain. Never invent ordering for mixed labels.
function calendarTail(periods: string[], current: string, count: number): string[] {
  const part = /^\d{4}-\d\d$/.test(current) ? 7 : /^\d{4}-\d\d-\d\d$/.test(current) ? 10 : 0;
  const timestamp = (s: string) => new Date(part === 7 ? s + "-01T00:00:00Z" : s + "T00:00:00Z");
  if (!part || !periods.every(s => {
    if (s.length !== part) return false;
    const d = timestamp(s);
    return Number.isFinite(+d) && d.toISOString().slice(0, part) === s;
  })) return [];
  const result: string[] = [];
  const d = timestamp(current);
  for (let i = 0; i < count; i++) {
    const key = d.toISOString().slice(0, part);
    if (key < periods[0]) break;
    result.unshift(key);
    if (part === 7) d.setUTCMonth(d.getUTCMonth() - 1);
    else d.setUTCDate(d.getUTCDate() - 1);
  }
  return result;
}

export const formatKpi = (n: number | null): string => n === null ? "缺失" :
  new Intl.NumberFormat("en-US", { maximumFractionDigits: 2 }).format(n);

export function kpiCard(rows: Row[], config: Record<string, unknown>) {
  const cfg: CardConfig = {
    period: periodName(config.period), value: periodName(config.value),
    group_field: periodName(config.group_field), group_value: periodName(config.group_value),
    current: periodName(config.current), baseline: periodName(config.baseline),
    direction: periodName(config.direction), unit: periodName(config.unit),
    trend: config.trend === true, points: chartNumber(config.points) ?? 5,
  };
  const byPeriod = new Map<string, number | null>();
  const scope = cfg.group_field ? periodName(cfg.group_value) : "";
  const empty = (problem: string) => ({ problem, points: [] as PeriodValue[], current: "", baseline: "",
    now: null as number | null, before: null as number | null, delta: null as number | null,
    rate: null as number | null, verdict: "", unit: cfg.unit ?? "" });
  if (!cfg.period || !cfg.value) return empty("先选择周期字段和数值字段");
  if (cfg.group_field && !scope) return empty("请选择一个分组，当前值和趋势将取同组数据");
  for (const row of rows) {
    if (cfg.group_field && periodName(chartCell(row, cfg.group_field)) !== scope) continue;
    const period = periodName(chartCell(row, cfg.period));
    if (!period) continue;
    if (byPeriod.has(period)) return empty("同一周期有多行，请选单个分组或绑定已按周期汇总的指标");
    byPeriod.set(period, chartNumber(chartCell(row, cfg.value)));
  }
  const periods = [...byPeriod.keys()].sort(order);
  if (!periods.length) return empty("这组数据没有可用周期");
  const current = cfg.current || periods[periods.length - 1];
  const past = periods.filter(s => order(s, current) < 0);
  const previous = calendarTail(periods, current, 2);
  const baseline = cfg.baseline || previous[previous.length - 2] || past[past.length - 1] || "";
  const now = byPeriod.get(current) ?? null, before = byPeriod.get(baseline) ?? null;
  const delta = now === null || before === null ? null : chartNumber(now - before);
  const rate = delta === null || !before ? null : chartNumber(delta / Math.abs(before) * 100);
  const verdict = delta === null ? "" : delta === 0 ? "持平" :
    cfg.direction === "higher" ? (delta > 0 ? "改善" : "变差") :
    cfg.direction === "lower" ? (delta < 0 ? "改善" : "变差") : "不评价";
  const count = Math.max(2, Math.min(12, Math.trunc(Number(cfg.points) || 5)));
  const calendar = calendarTail(periods, current, count);
  const window = calendar.length ? calendar : [...past, current].slice(-count);
  const points: PeriodValue[] = cfg.trend ? window.map(s => [s, byPeriod.get(s) ?? null]) : [];
  return { problem: "", points, current, baseline, now, before, delta, rate, verdict, unit: cfg.unit ?? "" };
}

export const signedKpi = (n: number) => (n > 0 ? "+" : "") + formatKpi(n);
