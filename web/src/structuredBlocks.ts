import { isRow } from "./chartData";
import type { Block } from "./types";

export function scopeTemplate(config: Block["config"]): string {
  return String(config.text ?? config.scope ?? config.lead ?? "");
}

const scopeTokens = /\{[a-zA-Z_][a-zA-Z0-9_.]*(?::[a-z][a-z0-9_]*)?\}/g;
const standardTokens = "{sample_total} {sample_total_all} {month_count} {province_scope}";

export function scopePreviewFor(block: Block, values: Record<string, unknown>) {
  const requested = (scopeTemplate(block.config) + " " + standardTokens).match(scopeTokens) ?? [];
  return { scopeValues: Object.fromEntries(requested.map(token => [token, values[token]])) };
}

export function scopeText({ config, data }: Block): string {
  const values = isRow(data?.scopeValues) ? data.scopeValues : {};
  return scopeTemplate(config).replace(scopeTokens, token => {
    const value = values[token];
    return typeof value === "string" ? value : "—";
  });
}

export function matrixRows({ config, data }: Block) {
  const raw = data?.[String(config.rows ?? "items")];
  const subKey = String(config.sub_name ?? "by_category");
  const rows = Array.isArray(raw) ? raw.filter(isRow) : [];
  const totals = new Map<string, number>();
  const counts = new Map<string, Map<string, number>>();
  const outer = new Map<string, number>();
  const integer = (value: unknown) => Number.isFinite(Number(value ?? 0)) ? Math.trunc(Number(value ?? 0)) : 0;
  for (const row of rows) {
    const key = String(row.key ?? "");
    outer.set(key, integer(row.count));
    let group = counts.get(key);
    if (!group) {
      group = new Map();
      counts.set(key, group);
    }
    const source = row[subKey];
    for (const cell of Array.isArray(source) ? source.filter(isRow) : []) {
      const name = String(cell.key ?? "");
      const count = integer(cell.count);
      group.set(name, count);
      totals.set(name, (totals.get(name) ?? 0) + count);
    }
  }
  const sorted = [...totals.entries()].sort((a, b) => b[1] - a[1]);
  const limit = Math.max(0, integer(config.column_limit));
  const columns = (limit ? sorted.slice(0, limit) : sorted).map(([key, total]) => ({ key, total }));
  return {
    columns,
    total: [...outer.values()].reduce((sum, value) => sum + value, 0),
    rows: rows.map(row => {
      const key = String(row.key ?? "");
      return { key, total: outer.get(key) ?? 0, cells: columns.map(c => counts.get(key)?.get(c.key) ?? 0) };
    }),
  };
}
