import type { Block, FindingItem, ReportPreview } from "./types";

export function findingItems(block: Block): FindingItem[] {
  return Array.isArray(block.config.items) ? block.config.items : [];
}

export function editableFindings(report: ReportPreview) {
  for (const section of (report.chapters ?? []).flatMap(ch => ch.sections)) {
    if (!section.findings) continue;
    const { metric, items, title, ...other } = section.findings;
    const source = String(metric || "");
    const cleaned = (items ?? []).map(item => {
      const row = { ...item };
      if (row.text == null) delete row.text;
      if (row.metric == null) delete row.metric;
      return row;
    });
    const unique = new Set(cleaned.map(it => it.metric || source));
    const single = !source && unique.size === 1 && cleaned[0]?.metric;
    const id = single || source;
    if (single) for (const row of cleaned) delete row.metric;
    const match = id ? section.blocks.find(b => b.metric === id && b.data) : undefined;
    section.blocks.push({
      type: "findings", metric: id, data: section.findingsData ?? match?.data ?? null,
      sample: section.findingsData?._sample === true || match?.sample,
      config: { ...other, ...(title != null ? { title } : {}), items: cleaned },
    });
  }
  return report;
}

function explicitMetricToken() {
  return /\{\{?([a-zA-Z_][\w-]*)::[a-zA-Z_][\w.-]*(?::[a-z][a-z0-9_]*)?\}\}?(?:[ \t]*(?:个百分点|小时|分钟|万元|千元|万件|万条|%|％|秒|元|万|条|件|次|人))?/g;
}

function proseMetrics(source: unknown) {
  return typeof source === "string" ? [...source.matchAll(explicitMetricToken())].map(m => m[1]) : [];
}

export function retainedFindingSources(before: Block, after: Block) {
  if (before.type !== "findings" || after.type !== "findings") return [];
  const previous = findingItems(before);
  const items = findingItems(after);
  if (previous.length !== items.length) return [];

  const retained = new Map<string, Set<number>>();
  function add(metric: string, index: number) {
    const matching = retained.get(metric) ?? new Set<number>();
    matching.add(index + 1);
    retained.set(metric, matching);
  }

  for (const [index, item] of items.entries()) {
    const explicit = proseMetrics(item.text);
    const oldDefault = before.metric;
    if (oldDefault && oldDefault !== after.metric &&
        (item.metric === oldDefault || explicit.includes(oldDefault))) add(oldDefault, index);
    const oldItem = previous[index].metric || oldDefault;
    const newItem = item.metric || after.metric;
    if (oldItem && oldItem !== newItem && previous[index].text === item.text && explicit.includes(oldItem))
      add(oldItem, index);
  }
  return [...retained].map(([metric, items]) => ({ metric, items: [...items] }));
}

export function requiredMetrics(block: Block): string[] {
  const ids = block.metric ? [block.metric] : [];
  if (block.type === "evidence_paragraphs" && typeof block.config.aux_evidence_metric === "string" && block.config.aux_evidence_metric)
    ids.push(block.config.aux_evidence_metric);
  const lookup = block.config?.province_column;
  if (lookup && typeof lookup === "object" && "metric" in lookup && typeof lookup.metric === "string")
    ids.push(lookup.metric);
  if (block.type === "findings") {
    for (const item of findingItems(block)) {
      if (item.metric) ids.push(item.metric);
      ids.push(...proseMetrics(item.text));
    }
  }
  if (!block.config?.ledger_only) {
    if (["text", "template", "scope"].includes(block.type)) ids.push(...proseMetrics(block.config?.text));
    if (block.type === "table" || block.type === "chart") {
      for (const slot of ["lead", "note", "tail"]) ids.push(...proseMetrics(block.config?.[slot]));
    }
  }
  if (block.type === "row") {
    if (Array.isArray(block.config?.blocks)) {
      for (const child of block.config.blocks) {
        if (!child || typeof child !== "object") continue;
        const { type = "table", metric = "", ...config } = child;
        ids.push(...requiredMetrics({ type, metric, config, data: null }));
      }
    } else if (Array.isArray(block.data?.children)) {
      for (const child of block.data.children) ids.push(...requiredMetrics(child));
    }
  }
  return [...new Set(ids)];
}

export function findingSignature(value: unknown) {
  return JSON.stringify(value ?? null, (_, v) => {
    if (v && typeof v === "object" && !Array.isArray(v)) {
      return Object.fromEntries(Object.keys(v).sort().filter(key => v[key] != null).map(key => [key, v[key]]));
    }
    return v;
  });
}

export interface ReferenceIssue {
  kind?: string;
  metric?: string;
  ref: string;
  reason: string;
}

interface FindingPreviewRow {
  metric: string;
  source: string | null;
  text: string;
  issues: ReferenceIssue[];
}

export function findingText(block: Block, item: FindingItem, index: number): FindingPreviewRow {
  const metric = item.metric || block.metric;
  const source = item.text ?? null;
  const rows = block.data?._findingPreview as FindingPreviewRow[] | undefined;
  const same = (row: FindingPreviewRow | undefined) => row?.metric === metric && row.source === source;
  const cached = Array.isArray(rows) && (same(rows[index]) ? rows[index] : rows.find(same));
  if (cached) return cached;
  const data = metric === block.metric ? block.data : null;
  const text = source !== null
    ? source.replace(numberedToken(), "〔保存后核对编号〕").replace(/\{\{?(?:[a-zA-Z_][\w-]*::)?[a-zA-Z_][\w.-]*(?::[a-z][a-z0-9_]*)?\}\}?(?:[ \t]*(?:个百分点|小时|分钟|万元|千元|万件|万条|%|％|秒|元|万|条|件|次|人))?/g, "〔保存后核对字段〕")
    : String(data?.text || data?._finding_notice || data?._error || "待生成指标文本，或在属性中填写结论");
  return { metric, source, text, issues: [] };
}

interface ProsePreview {
  source: string;
  text: string;
  issues: ReferenceIssue[];
}

export function pendingProse(source: string) {
  return source.replace(numberedToken(), "〔保存后核对编号〕")
    .replace(explicitMetricToken(), "〔保存后核对字段〕");
}

export function prosePreview(block: Block, slot: string, source: string): ProsePreview | undefined {
  const value = (block.data?._prosePreview as Record<string, ProsePreview> | undefined)?.[slot];
  return value?.source === source ? value : undefined;
}

interface NumberedPreview {
  source: string;
  values: Record<string, string>;
  issues: ReferenceIssue[];
}

export function numberedToken() {
  return /\{\{(?:table|figure)_(?:no|ref)\s*:\s*[^{}]+?\}\}|\{(?:table|figure)_(?:no|ref)\s*:\s*[^{}]+?\}/g;
}

export function numberedPreview(block: Block, text: string): NumberedPreview | undefined {
  const preview = block.data?._numberedReferences as NumberedPreview | undefined;
  return preview?.source === text ? preview : undefined;
}
