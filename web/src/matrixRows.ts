type Bucket = Record<string, unknown>;
function buckets(value: unknown): Bucket[] {
  return Array.isArray(value) ? value.filter(item => item && typeof item === "object") : [];
}
function count(row: Bucket) {
  const value = Number(row.count);
  return Number.isFinite(value) ? Math.trunc(value) : 0;
}
export function matrixRows(data: Bucket, config: Bucket) {
  const rows = buckets(data[String(config.rows ?? "items")]);
  const sub = String(config.sub_name ?? "by_category");
  const total = String(config.total_label ?? "合计");
  const sums = new Map<string, number>();
  const items = rows.map(row => {
    const cells = new Map<string, number>();
    for (const item of buckets(row[sub])) {
      const key = String(item.key ?? "—");
      sums.set(key, (sums.get(key) ?? 0) + count(item));
      cells.set(key, count(item));
    }
    return { name: String(row.key ?? "—"), cells, count: count(row) };
  });
  const keys = [...sums.keys()].sort((a, b) => sums.get(b)! - sums.get(a)!);
  const limit = Math.trunc(Number(config.column_limit));
  const shown = limit ? keys.slice(0, limit) : keys;
  return {
    headers: [String(config.outer_label ?? "月份"), ...shown, total],
    rows: items.map(item => [item.name, ...shown.map(key => item.cells.get(key) ?? 0), item.count]),
    footer: [total, ...shown.map(key => sums.get(key)!), items.reduce((sum, item) => sum + item.count, 0)],
  };
}
