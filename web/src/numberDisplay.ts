/** Presentation-only counterpart of render/number_display.py. */
export type NumberDisplay = {
  kind?: "number" | "ratio" | "percent" | "pp" | "raw" | "date" | "text" | "link";
  digits?: number; group?: boolean; prefix?: string; suffix?: string; missing?: string;
  sign?: boolean; negative?: "minus" | "parentheses"; symbol?: boolean;
  compact?: boolean; compact_at?: number; pattern?: string; date_style?: "iso" | "month_cn" | "month_year";
  max_chars?: number; alert_below?: number; alert_above?: number;
};
export type ColumnDisplay = NumberDisplay | { source: "global" };
export type DisplayCategory = "integer" | "money" | "duration" | "score" | "percent" | "points";
export type DisplayPolicy = { global?: NumberDisplay; metrics?: Record<string, NumberDisplay>;
  categories?: Partial<Record<DisplayCategory, NumberDisplay>> };
const categories: Record<string, DisplayCategory> = {
  int:"integer", money:"money", currency:"money", hours:"duration", score:"score",
  percent:"percent", percent1:"percent", percent2:"percent", pct:"percent", pct1:"percent",pct2:"percent",
  share:"percent", pp:"points",
};
export type DisplaySource = "column" | "metric" | "global" | "legacy";

const legacyFormats: Record<string, [NumberDisplay["kind"], number, boolean]> = {
  int: ["number", 0, true], float: ["number", 2, true], hours: ["number", 1, true],
  percent: ["percent", 2, false], percent1: ["percent", 1, false], percent2: ["percent", 2, false],
  pct: ["percent", 2, false], pct1: ["percent", 1, false], pct2: ["percent", 2, false],
  share: ["ratio", 2, false], pp: ["pp", 2, false], score: ["number", 2, false],
};
const formatPart = /^(?:(?<before>"[^"\u0000-\u001f]{0,32}"))?(?<sign>[+-])?(?<digits>#,##0|0)(?<decimals>\.0{1,6})?(?<pct>%)?(?<after>"[^"\u0000-\u001f]{0,32}")?$/u;

export function parseNumberPattern(pattern: string): NumberDisplay | undefined {
  if (pattern.length > 100) return undefined;
  const pieces = /^((?:"[^"]*"|[^;"])+?)(?:;((?:"[^"]*"|[^;"])+))?$/u.exec(pattern);
  const part = pieces?.[1]?.match(formatPart)?.groups;
  const neg = pieces?.[2]?.match(formatPart)?.groups;
  if (!part || part.sign === "-" || (pieces?.[2] && (
    !neg || neg.sign !== "-" || ["before","digits","decimals","pct","after"].some(k => neg[k] !== part[k])
  ))) return undefined;
  return {
    kind: part.pct ? "ratio" : "number", digits: (part.decimals?.length ?? 1) - 1,
    group: part.digits === "#,##0", sign: part.sign === "+", negative: "minus",
    prefix: part.before?.slice(1,-1) ?? "", suffix: part.after?.slice(1,-1) ?? "", symbol: true,
  };
}

export function displayRuleProblem(rule: NumberDisplay): string {
  if (rule.pattern && !parseNumberPattern(rule.pattern)) return '仅支持如 #,##0.00、0.0%、0.00"小时"、+#,##0.00;-#,##0.00';
  if (rule.digits != null && (!Number.isInteger(rule.digits) || rule.digits < 0 || rule.digits > 6)) return "小数位为 0–6";
  if (rule.max_chars != null && (!Number.isInteger(rule.max_chars) || rule.max_chars < 1 || rule.max_chars > 400)) return "文本截断为 1–400 字";
  if ([rule.prefix,rule.suffix,rule.missing].some(x => x != null && (x.length > 40 || /[\u0000-\u001f\u007f"]/.test(x)))) return "前后缀及空值文字最多 40 字，不可含双引号或控制字符";
  if ([rule.compact_at,rule.alert_below,rule.alert_above].some(x => x != null && !Number.isFinite(x))
      || (rule.compact_at != null && rule.compact_at < 10000)) return "请输入有效阈值，简写从 10,000 起";
  return "";
}

export function displayRule(policy: DisplayPolicy | undefined, metric: string, own?: ColumnDisplay, legacy?: string):
  { rule?: NumberDisplay; source: DisplaySource } {
  const useGlobal = !!own && "source" in own && own.source === "global";
  const choices: [NumberDisplay | undefined, DisplaySource][] = [
    ...(!useGlobal ? [[own as NumberDisplay | undefined, "column"], [policy?.metrics?.[metric], "metric"]] as [NumberDisplay | undefined, DisplaySource][] : []),
    [legacy ? policy?.categories?.[categories[legacy]] : undefined, "global"],
    [policy?.global, "global"],
  ];
  for (const [rule, source] of choices) {
    if (rule && Object.keys(rule).length && !displayRuleProblem(rule)) return { rule, source };
  }
  return { source: "legacy" };
}

export function displayLabel(value: unknown, rule: NumberDisplay, legacy?: string) {
  const [kind, digits, group] = legacyFormats[legacy || ""] ?? ["number", 2, true];
  const spec: NumberDisplay = { kind, digits, group, ...rule };
  if (["ratio","percent","pp"].includes(rule.kind || "") && rule.group == null) spec.group = false;
  const custom = rule.pattern && parseNumberPattern(rule.pattern);
  if (custom) {
    const basis = spec.kind;
    Object.assign(spec, custom);
    if (custom.kind === "ratio" && ["percent","pp"].includes(basis || "")) spec.kind = basis;
  }
  if (value == null || value === "" || typeof value === "number" && !Number.isFinite(value)) return spec.missing ?? "—";
  if (spec.kind === "date" && typeof value === "string") {
    const parts = /^(\d{4})-(\d{2})(?:-(\d{2}))?$/u.exec(value);
    if (!parts) return value;
    const year = Number(parts[1]), month = Number(parts[2]), day = Number(parts[3] || 1);
    const check = new Date(0);
    check.setUTCFullYear(year, month - 1, day);
    if (!year || check.getUTCFullYear() !== year || check.getUTCMonth() !== month - 1 || check.getUTCDate() !== day) return value;
    return spec.date_style === "month_cn" ? `${year}年${month}月` : spec.date_style === "month_year" ? `${parts[2]}/${year}` : value;
  }
  if (spec.kind === "text" || spec.kind === "link") {
    const chars = Array.from(String(value));
    return spec.max_chars != null && chars.length > spec.max_chars ? chars.slice(0,spec.max_chars).join("") + "…" : String(value);
  }
  if (typeof value !== "number" || spec.kind === "raw" || spec.kind === "date") return String(value);
  let mag = Math.abs(value), unit = "";
  if (spec.kind === "ratio") mag *= 100;
  if (spec.compact && spec.kind === "number" && mag >= (spec.compact_at ?? 100000)) {
    unit = mag >= 100000000 ? "亿" : "万";
    mag /= unit === "亿" ? 100000000 : 10000;
  }
  if (spec.symbol !== false) unit += ["ratio","percent"].includes(spec.kind || "") ? "%" : spec.kind === "pp" ? "PP" : "";
  const d = spec.digits ?? 2;
  const number = Number.isFinite(mag)
    ? new Intl.NumberFormat("en-US", { useGrouping: spec.group ?? true, minimumFractionDigits: d, maximumFractionDigits: d }).format(mag)
    : String(mag);
  const label = (spec.prefix ?? "") + number + unit + (spec.suffix ?? "");
  return value < 0 ? spec.negative === "parentheses" ? `(${label})` : "-" + label : (spec.sign ? "+" : "") + label;
}

export function displayAlert(value: unknown, rule?: NumberDisplay) {
  return typeof value === "number" && Number.isFinite(value) &&
    ((rule?.alert_below != null && value < rule.alert_below) || (rule?.alert_above != null && value > rule.alert_above));
}

export function displayLink(value: unknown, rule?: NumberDisplay) {
  if (rule?.kind !== "link" || typeof value !== "string" || !/^https?:\/\//i.test(value) || value.length > 2048 || /[\s\u0000-\u001f]/u.test(value)) return;
  try {
    const url = new URL(value);
    if (["http:","https:"].includes(url.protocol) && url.hostname && !url.username && !url.password) return value;
  } catch { /* Non-URLs are ordinary text. */ }
}


// An explicit wanN is always in 万, never switches large values to 亿.
export function templateWan(value: unknown, kind: string, policy?: DisplayPolicy, metric = "") {
  const match = /^(?:wan|w)([0-6])?$/u.exec(kind);
  if (!match || typeof value !== "number" || !Number.isFinite(value)) return undefined;
  if (Math.abs(value) < 10000) return new Intl.NumberFormat("en-US", { maximumFractionDigits: 0 }).format(Math.round(value));
  const { rule } = displayRule(policy, metric, undefined, "int");
  return displayLabel(value / 10000, { digits: match[1] == null ? rule?.digits ?? 1 : +match[1], group:false, suffix:"万" });
}
