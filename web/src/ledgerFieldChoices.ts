import type { ModuleSchema, ReportPreview } from "./types";

export type FieldChoices = {
  groups: Map<string, string[]>;
  origins: Map<string, "observed" | "declared">;
};
const record = (v: unknown): v is Record<string, unknown> => !!v && typeof v === "object" && !Array.isArray(v);

function keysOf(row: Record<string, unknown>, keys: Set<string>, prefix = "", depth = 0) {
  if (depth >= 8 || keys.size >= 250) return;
  for (const [key, value] of Object.entries(row)) {
    if (!key || key.startsWith("_") || key.includes(".")) continue;
    const path = prefix + key;
    if (record(value)) keysOf(value, keys, path + ".", depth + 1);
    else keys.add(path);
    if (keys.size >= 250) return;
  }
}

export function observedGroups(data: unknown) {
  const groups = new Map<string, string[]>();
  if (!record(data) || data._error || ["failed", "missing_source", "error"].includes(String(data.status))) return groups;
  for (const [name, value] of Object.entries(data)) {
    if (name.startsWith("_")) continue;
    if (record(value) && Object.keys(value).length) {
      // Ordinary ledger writer accepts a mapping as key/count rows too.
      groups.set(name, ["key", "count"]);
      continue;
    }
    if (!Array.isArray(value)) continue;
    const keys = new Set<string>();
    for (const row of value.slice(0, 500)) if (record(row)) keysOf(row, keys);
    if (keys.size) groups.set(name, [...keys]);
  }
  return groups;
}

/** Only consume the current server-validated real preview; never issue a query. */
export function ledgerPreviewFields(preview?: ReportPreview | null) {
  const metrics = new Map<string, Map<string, string[]>>();
  if (!preview || preview.mock !== false) return metrics;
  for (const chapter of preview.chapters) for (const section of chapter.sections) for (const block of section.blocks) {
    if (!block.metric || block.sample || (block.data?.id && block.data.id !== block.metric)) continue;
    const seen = metrics.get(block.metric) ?? new Map<string, string[]>();
    for (const [rows, fields] of observedGroups(block.data)) {
      seen.set(rows, [...new Set([...(seen.get(rows) ?? []), ...fields])]);
    }
    metrics.set(block.metric, seen);
  }
  return metrics;
}

export function fieldChoices(module: ModuleSchema | undefined, observed?: Map<string, string[]>,
                             resultSchema: unknown = module?.result_schema): FieldChoices {
  const groups = new Map<string, string[]>();
  const origins: FieldChoices["origins"] = new Map();
  if (record(resultSchema) && record(resultSchema.rowSets)) {
    for (const [name, cols] of Object.entries(resultSchema.rowSets)) {
      if (!record(cols) || !Object.keys(cols).length) continue;
      groups.set(name, Object.keys(cols));
      origins.set(name, "declared");
    }
  }
  for (const [name, keys] of observed ?? []) {
    if (!keys.length) continue;
    groups.set(name, keys);
    origins.set(name, "observed");
  }
  return { groups, origins };
}

export function ledgerTrialKey() {
  return Array.from(crypto.getRandomValues(new Uint8Array(16)), n => n.toString(16).padStart(2, "0")).join("");
}
