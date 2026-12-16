import { chartNumber, isRow } from "./chartData.ts";

const tones = ["bad", "neutral", "good"] as const;
export type Tone = typeof tones[number];
type Level = { label: string; tone: Tone };
type Cut = { at: number; equal: "lower" | "upper" };
export type Ranges = { mode: "ranges"; cuts: Cut[]; levels: Level[] };
export type Direction = { mode: "direction"; good: "up" | "down" | "none"; tolerance: number };
export type Mark = { text: string; tone: Tone; plus?: boolean };

const finiteNumber = (n: unknown): n is number => typeof n === "number" && Number.isFinite(n);

export const defaultRanges = (): Ranges => ({
  mode: "ranges",
  cuts: [{ at: 60, equal: "upper" }, { at: 80, equal: "upper" }],
  levels: [{ label: "提醒", tone: "bad" }, { label: "关注", tone: "neutral" }, { label: "达标", tone: "good" }],
});

export function rangeRule(v: unknown): Ranges | null {
  if (!isRow(v) || v.mode !== "ranges" || !Array.isArray(v.cuts) || v.cuts.length < 1 || v.cuts.length > 5 ||
      !Array.isArray(v.levels) || v.levels.length !== v.cuts.length + 1 ||
      !v.cuts.every((c, i, all) => isRow(c) && finiteNumber(c.at) && (c.equal === "lower" || c.equal === "upper") &&
        (i === 0 || all[i - 1].at < c.at)) ||
      !v.levels.every(l => isRow(l) && typeof l.label === "string" && l.label.length <= 24 && tones.includes(l.tone as Tone))) return null;
  return v as unknown as Ranges;
}

export function directionRule(v: unknown): Direction | null {
  if (!isRow(v) || v.mode !== "direction" || (v.good !== "up" && v.good !== "down" && v.good !== "none") ||
      !finiteNumber(v.tolerance) || v.tolerance < 0) return null;
  return v as unknown as Direction;
}

function levelText(level: Level, index: number) {
  return level.label.trim().replace(/\s+/g, " ") || `第 ${index + 1} 档`;
}

export function matchRange(rule: Ranges, raw: unknown) {
  const n = chartNumber(raw);
  if (n === null) return null;
  const cut = rule.cuts.findIndex(c => n < c.at || (n === c.at && c.equal === "lower"));
  return cut < 0 ? rule.cuts.length : cut;
}

export function rangeLegend(rule: Ranges) {
  return rule.levels.map((level, i) => {
    const lo = rule.cuts[i - 1];
    const hi = rule.cuts[i];
    const bounds = `${lo?.equal === "upper" ? "[" : "("}${lo?.at ?? "−∞"}, ${hi?.at ?? "+∞"}${hi?.equal === "lower" ? "]" : ")"}`;
    return { bounds, text: levelText(level, i), tone: level.tone };
  });
}

export function directionLegend(rule: Direction) {
  const good = rule.good === "up" ? "上升为改善" : rule.good === "down" ? "下降为改善" : "只标方向";
  return `${good}；持平容差 ±${rule.tolerance}（按原值单位）`;
}

export function tableMark(raw: unknown, rule: Ranges | Direction | null): Mark | null {
  if (!rule) return null;
  if (rule.mode === "ranges") {
    const i = matchRange(rule, raw);
    if (i === null) return null;
    return { text: levelText(rule.levels[i], i), tone: rule.levels[i].tone };
  }
  const n = chartNumber(raw);
  if (n === null) return { text: "无可比值", tone: "neutral" };
  if (n === 0) return { text: "→ 零变化", tone: "neutral" };
  if (Math.abs(n) <= rule.tolerance) return { text: "→ 持平", tone: "neutral", plus: n > 0 };
  const up = n > 0;
  const arrow = up ? "↑" : "↓";
  if (rule.good === "none") return { text: `${arrow} ${up ? "上升" : "下降"}`, tone: "neutral", plus: up };
  const good = up === (rule.good === "up");
  return { text: `${arrow} ${good ? "改善" : "不利"}`, tone: good ? "good" : "bad", plus: up };
}
