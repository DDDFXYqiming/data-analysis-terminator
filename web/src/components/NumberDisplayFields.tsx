import { useEffect, useState } from "react";
import { displayLabel, displayRule, displayRuleProblem, type NumberDisplay, type ColumnDisplay, type DisplayPolicy } from "../numberDisplay";

const kinds: [NumberDisplay["kind"], string][] = [
  [undefined, "沿用指标的数值含义"], ["number","数字"], ["ratio","比例显示为百分比（0.0726 → 7.26%）"],
  ["percent","已有百分数（7.26 → 7.26%）"], ["pp","百分点（7.26 → 7.26PP）"], ["raw","保留原值"],
  ["date","日期"], ["text","文本"], ["link","HTTP/HTTPS 链接"],
];
const numberInput = (value: string) => value === "" ? undefined : Number(value);

export function NumberDisplayFields({ title, value, onChange, legacy, disabled }: {
  title: string; value: NumberDisplay | undefined; onChange: (next: NumberDisplay | undefined) => void;
  legacy?: string; disabled?: boolean;
}) {
  const rule = value ?? {};
  const set = <K extends keyof NumberDisplay>(key: K, next: NumberDisplay[K]) => {
    const update = { ...rule };
    if (next === undefined) delete update[key];
    else update[key] = next;
    onChange(Object.keys(update).length ? update : undefined);
  };
  const input = (key: "prefix" | "suffix" | "missing" | "pattern", label: string, len = 40) => (
    <label><span>{label}</span>
      <input aria-label={`${title} · ${label}`} value={rule[key] ?? ""} maxLength={len}
        onChange={e => set(key, e.target.value || (key === "missing" ? "" : undefined))} />
    </label>
  );
  const amount = (key: "digits" | "compact_at" | "alert_below" | "alert_above" | "max_chars",
    label: string, min?: number, max?: number) => (
    <label><span>{label}</span>
      <input type="number" aria-label={`${title} · ${label}`} min={min} max={max}
        step={key.startsWith("alert") ? "any" : 1} value={rule[key] ?? ""} onChange={e => set(key, numberInput(e.target.value))} />
    </label>
  );
  const toggle = (key: "group" | "sign" | "symbol" | "compact", label: string) => (
    <label><span>{label}</span>
      <select aria-label={`${title} · ${label}`} value={rule[key] == null ? "" : String(rule[key])}
        onChange={e => set(key, e.target.value === "" ? undefined : e.target.value === "true")}>
        <option value="">沿用</option><option value="true">开启</option><option value="false">关闭</option>
      </select>
    </label>
  );
  const problem = displayRuleProblem(rule);
  const numeric = !["date","text","link","raw"].includes(rule.kind ?? "");
  return <fieldset className="measure-options" disabled={disabled}>
    <legend>{title}</legend>
    <label><span>类型</span>
      <select aria-label={`${title} · 类型`} value={rule.kind ?? ""}
        onChange={e => set("kind", (e.target.value || undefined) as NumberDisplay["kind"])}>
        {kinds.map(([kind,label]) => <option key={kind || "base"} value={kind ?? ""}>{label}</option>)}
      </select>
    </label>
    {numeric && <>
      {amount("digits","小数位",0,6)}{toggle("group","千分位")}
      {input("prefix","前缀")}{input("suffix","单位后缀")}
      {toggle("sign","显示正号")}{toggle("symbol","显示 % 或 PP")}
      <label><span>负数</span><select aria-label={`${title} · 负数`} value={rule.negative ?? ""}
        onChange={e => set("negative",(e.target.value || undefined) as NumberDisplay["negative"])}>
        <option value="">默认负号</option><option value="parentheses">括号</option>
      </select></label>
      {toggle("compact","万/亿简写")}{rule.compact && amount("compact_at","简写阈值",10000)}
      {input("pattern","自定义格式串",100)}
      {amount("alert_below","低于此值标红")}{amount("alert_above","高于此值标红")}
    </>}
    {rule.kind === "date" && <label><span>日期样式</span>
      <select aria-label={`${title} · 日期样式`} value={rule.date_style ?? "iso"}
        onChange={e => set("date_style", e.target.value as NumberDisplay["date_style"])}>
        <option value="iso">2026-09</option><option value="month_cn">2026年9月</option><option value="month_year">09/2026</option>
      </select></label>}
    {(rule.kind === "text" || rule.kind === "link") && amount("max_chars","截断字数",1,400)}
    {input("missing","空值显示")}
    <button type="button" disabled={!value} onClick={() => onChange(undefined)}>恢复继承</button>
    {problem ? <p role="alert">{problem}</p> : value && <p>示例：{
      displayLabel(rule.kind === "date" ? "2026-09" : ["text","link"].includes(rule.kind ?? "") ? "这是格式示例" : 1234.567, rule, legacy)
    }；空值：{displayLabel(null, rule, legacy) || "（留空）"}</p>}
    <p>只改显示，不改取数或原值。Excel 保留数值、空白和原始文本类型；万/亿换算、比例隐藏 %、文本日期变换或截断不写回原值。</p>
  </fieldset>;
}

export function ColumnNumberDisplay({ title, value, legacy, policy, metric, onChange }: {
  title: string; value?: ColumnDisplay; legacy?: string; policy?: DisplayPolicy;
  metric: string; onChange: (value?: ColumnDisplay) => void;
}) {
  const mode = value && "source" in value ? "global" : value ? "override" : "inherit";
  const effective = displayRule(policy, metric, value, legacy);
  const labels = { column: "本列自定义", metric: "继承指标默认", global: "继承全局默认", legacy: "旧格式 / 原值" };
  const [custom, setCustom] = useState(mode === "override");
  const [draft, setDraft] = useState<NumberDisplay | undefined>(mode === "override" ? value as NumberDisplay : undefined);
  useEffect(() => {
    setCustom(mode === "override");
    setDraft(mode === "override" ? value as NumberDisplay : undefined);
  }, [value, mode, metric]);
  return <details aria-label={title}>
    <summary>{labels[effective.source]}{effective.rule?.digits != null ? ` · ${effective.rule.digits} 位小数` : ""}</summary>
    <label>选择格式来源
      <select aria-label={title + " · 来源"} value={custom ? "override" : mode} onChange={e => {
        const choice = e.target.value;
        if (choice === "override") { setCustom(true); setDraft(effective.rule ?? {digits: 2}); }
        else { setCustom(false); onChange(choice === "global" ? { source:"global" } : undefined); }
      }}>
        <option value="inherit">按指标、全局顺序继承</option>
        <option value="global">跳过指标，直接继承全局</option>
        <option value="override">本列自定义</option>
      </select>
    </label>
    {custom && <>
      <NumberDisplayFields title={title} value={draft} onChange={setDraft} legacy={legacy} />
      <button type="button" disabled={!!draft && !!displayRuleProblem(draft)} onClick={() => onChange(draft)}>应用本列格式</button>
    </>}
  </details>;
}
