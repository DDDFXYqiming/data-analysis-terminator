export type Row = Record<string, unknown>;

export function isRow(value: unknown): value is Row {
  return value !== null && typeof value === "object" && !Array.isArray(value);
}

export function chartRowsKey(data: Row | null, configured: unknown) {
  if (configured != null) return String(configured);
  return ["items", "points", "buckets"].find((key) => {
    const rows = data?.[key];
    return Array.isArray(rows) ? rows.length > 0 : isRow(rows) && Object.keys(rows).length > 0;
  }) ?? "items";
}

export function chartRows(data: Row | null, key: string): Row[] {
  const source = data ? chartCell(data, key) : undefined;
  if (Array.isArray(source)) return source.filter(isRow);
  if (isRow(source)) return Object.entries(source).map(([key, count]) => ({ key, count }));
  return [];
}

export function chartRowOptions(data: Row | null, forTable = false) {
  return Object.keys(data ?? {}).filter((key) => {
    const rows = data?.[key];
    if (!Array.isArray(rows)) return false;
    if (forTable) return rows.some(isRow) || rows.every((r) => r == null);
    return rows.some(isRow) && rows.every((r) => r == null || isRow(r));
  });
}

export function chartCell(row: Row, key: string): unknown {
  if (Object.prototype.hasOwnProperty.call(row, key)) return row[key];
  let cell: unknown = row;
  for (const part of key.split(".")) {
    if (Array.isArray(cell) && /^\d+$/.test(part)) cell = cell[Number(part)];
    else if (isRow(cell) && Object.prototype.hasOwnProperty.call(cell, part)) cell = cell[part];
    else return undefined;
  }
  return cell;
}

export function chartNumber(value: unknown) {
  if (typeof value !== "number" && !(typeof value === "string" && /^[+-]?(?:\d+\.?\d*|\.\d+)(?:e[+-]?\d+)?$/i.test(value.trim()))) return null;
  return Number.isFinite(Number(value)) ? Number(value) : null;
}

export function chartFields(rows: Row[], configured: string[]) {
  const keys = new Set(rows.flatMap(Object.keys));
  configured.forEach((key) => keys.add(key));
  const labelRank = (f: { key: string; numeric: boolean }) => {
    if (["key_as_string", "category", "date", "month", "time", "label", "name"].includes(f.key)) return 0;
    if (f.key === "key") return 1;
    return f.numeric ? 3 : 2;
  };
  return Array.from(keys).flatMap((key) => {
    const cells = rows.map((row) => chartCell(row, key)).filter((v) => v != null && !(typeof v === "string" && !v.trim()));
    if (!cells.length || !cells.every((v) => typeof v === "string" || chartNumber(v) !== null)) return [];
    return [{ key, numeric: cells.every((v) => chartNumber(v) !== null) }];
  }).sort((a, b) => labelRank(a) - labelRank(b));
}
