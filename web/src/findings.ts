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
      type: "findings", metric: id, data: match?.data ?? null, sample: match?.sample,
      config: { ...other, ...(title != null ? { title } : {}), items: cleaned },
    });
  }
  return report;
}

export function requiredMetrics(block: Block): string[] {
  const ids = block.metric ? [block.metric] : [];
  if (block.type === "findings") {
    for (const item of findingItems(block)) if (item.metric) ids.push(item.metric);
  }
  if (block.type === "row" && Array.isArray(block.data?.children)) {
    for (const child of block.data.children) ids.push(...requiredMetrics(child));
  }
  return ids;
}

export function findingSignature(value: unknown) {
  return JSON.stringify(value ?? null, (_, v) => {
    if (v && typeof v === "object" && !Array.isArray(v)) {
      return Object.fromEntries(Object.keys(v).sort().filter(key => v[key] != null).map(key => [key, v[key]]));
    }
    return v;
  });
}
