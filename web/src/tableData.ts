import { chartRowOptions, chartRows, isRow } from "./chartData";
import type { Block } from "./types";

type Column = Record<string, unknown> & { key: string };

function isColumn(value: unknown): value is Column {
  return isRow(value) && typeof value.key === "string" && !!value.key.trim();
}

function fieldKeys(rows: Record<string, unknown>[]) {
  const keys = new Set<string>();
  const visit = (key: string, value: unknown) => {
    if (!key.trim()) return;
    if (isRow(value) || Array.isArray(value)) {
      for (const [part, cell] of Object.entries(value)) visit(`${key}.${part}`, cell);
    } else {
      keys.add(key);
    }
  };
  for (const row of rows) {
    for (const [key, value] of Object.entries(row)) visit(key, value);
  }
  return [...keys];
}

function singleRow(data: Block["data"]): Record<string, unknown>[] {
  if (!data || Array.isArray(data)) return [];
  const scalars = Object.entries(data).filter(
    ([key, value]) =>
      key !== "id" &&
      value != null &&
      !isRow(value) &&
      !Array.isArray(value),
  );
  return scalars.length ? [data as Record<string, unknown>] : [];
}

export function tableData({ data, config }: Block) {
  const rowOptions = chartRowOptions(data, true);
  const legacyRows = ["items", "rows", String(config.rows ?? "items").trim()];
  for (const key of legacyRows) {
    if (isRow(data?.[key]) && !rowOptions.includes(key)) rowOptions.push(key);
  }
  const configuredRows = String(config.rows ?? "").trim();
  const rowsKey = configuredRows
    || ["items", "rows"].find((key) => rowOptions.includes(key))
    || rowOptions[0]
    || "items";
  // 数组取不到时，退回到「整份 data 就是一行」这条（见 singleRow 的说明）。
  const rows = chartRows(data, rowsKey);
  const effective = rows.length ? rows : singleRow(data);
  const fields = fieldKeys(effective);
  const raw = config.columns;
  const auto = raw === undefined || (Array.isArray(raw) && !raw.length);
  const columns: Column[] = auto ? fields.map((key) => ({ key, label: key }))
    : Array.isArray(raw) ? raw.filter(isColumn) : [];
  return { rowOptions, rowsKey, rows: effective, columns, fields, auto };
}
