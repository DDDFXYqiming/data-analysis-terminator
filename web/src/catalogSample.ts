import type { BlockData, Section } from "./types";

/**
 * 从当前档案的真实输出里挑一张「输出示意」。
 *
 * 不编示例：只在档案里已经有这个模块的非降级输出时，才拿它的头几行做示意。
 * 优先用真实数据，没有真实数据再看示例块（并标明「示例数据」）。
 */
export type SampleRow = { label: string; value: string; weight: number };

export type OutputSample =
  | { kind: "ranked"; rows: SampleRow[]; from: string; example: boolean }
  | { kind: "text"; text: string; from: string; example: boolean }
  | { kind: "scalar"; pairs: { label: string; value: string }[]; from: string; example: boolean };

const LABEL_KEYS = ["key_as_string", "key", "name", "label", "month", "date", "theme", "branch_name", "province", "region"];
const VALUE_KEYS = ["count", "doc_count", "value", "total", "share_pct"];
const LIST_KEYS = ["items", "points", "buckets", "rows", "top_coverage", "anomaly_rows"];
const TEXT_KEYS = ["text", "summary", "overall_text", "narrative", "comment"];
const SCALAR_KEYS = ["period_min", "period_max", "total", "doc_count", "value", "count", "sample_size", "covered_count", "shown", "share_pct"];
const SCALAR_LABELS: Record<string, string> = {
  period_min: "最早", period_max: "最晚", total: "总量", doc_count: "记录数", value: "数值",
  count: "计数", sample_size: "样本量", covered_count: "覆盖数", shown: "展示条数", share_pct: "占比",
};

function isObj(v: unknown): v is Record<string, unknown> {
  return !!v && typeof v === "object" && !Array.isArray(v);
}

function fmtNumber(v: number) {
  return v.toLocaleString("en-US", { maximumFractionDigits: 2 });
}

function textFrom(data: BlockData, from: string, example: boolean): OutputSample | null {
  for (const key of Object.keys(data)) {
    if (!TEXT_KEYS.includes(key) && !key.endsWith("_text")) continue;
    const v = data[key];
    if (typeof v !== "string" || !v.trim()) continue;
    const text = v.trim();
    return { kind: "text", text: text.length > 90 ? text.slice(0, 90) + "…" : text, from, example };
  }
  return null;
}

function rankedFrom(data: BlockData, from: string, example: boolean): OutputSample | null {
  for (const key of LIST_KEYS) {
    const raw = data[key];
    if (!Array.isArray(raw) || !raw.length) continue;
    const rows: { label: string; num: number }[] = [];
    for (const row of raw.slice(0, 12)) {
      if (!isObj(row)) continue;
      const label = LABEL_KEYS.map((k) => row[k]).find((v) => typeof v === "string" && v.trim()) as string | undefined;
      const valueKey = VALUE_KEYS.find((k) => typeof row[k] === "number" && Number.isFinite(row[k] as number));
      if (!label || !valueKey) continue;
      rows.push({ label: label.trim(), num: row[valueKey] as number });
    }
    if (!rows.length) continue;
    const top = rows.slice(0, 3);
    const max = Math.max(...top.map((r) => r.num), 1);
    return {
      kind: "ranked",
      rows: top.map((r) => ({ label: r.label, value: fmtNumber(r.num), weight: Math.max(6, Math.round((r.num / max) * 100)) })),
      from,
      example,
    };
  }
  return null;
}

function scalarFrom(data: BlockData, from: string, example: boolean): OutputSample | null {
  const pairs: { label: string; value: string }[] = [];
  for (const key of SCALAR_KEYS) {
    if (!(key in data)) continue;
    const v = data[key];
    const label = SCALAR_LABELS[key] ?? key;
    if (typeof v === "number" && Number.isFinite(v)) pairs.push({ label, value: fmtNumber(v) });
    else if (isObj(v) && typeof v.value_as_string === "string" && v.value_as_string.trim()) {
      pairs.push({ label, value: v.value_as_string.trim() });
    }
  }
  if (!pairs.length) return null;
  const seen = new Set<string>();
  const uniq = pairs.filter((p) => (seen.has(p.value) ? false : (seen.add(p.value), true)));
  return { kind: "scalar", pairs: uniq.slice(0, 4), from, example };
}

function fromBlock(data: BlockData, from: string, example: boolean): OutputSample | null {
  return textFrom(data, from, example) ?? rankedFrom(data, from, example) ?? scalarFrom(data, from, example);
}

/** 在档案的已渲染块里找属于 `moduleName` 的输出；没有就返回 null。 */
export function outputSample(
  moduleName: string,
  sections: Section[],
  definitions: Record<string, Record<string, unknown>>,
): OutputSample | null {
  let fallback: OutputSample | null = null;
  for (const section of sections) {
    for (const block of section.blocks) {
      const def = definitions[block.metric];
      if (!def || def.module !== moduleName) continue;
      const data = block.data;
      if (!isObj(data) || "_error" in data) continue;
      const from = section.title || "当前档案";
      const example = block.sample === true;
      const sample = fromBlock(data as unknown as BlockData, from, example);
      if (!sample) continue;
      if (!example) return sample;
      fallback = fallback ?? sample;
    }
  }
  return fallback;
}
