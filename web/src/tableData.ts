import { chartCell, chartNumber, chartRowOptions, chartRows, isRow } from "./chartData";
import { sortSparks, sparkColumn } from "./tableSparklines";
import type { Block } from "./types";
import { tableRankWindow } from "./tableRankWindow";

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

function rowFilter(rule: unknown): ((row: Record<string, unknown>) => boolean) | null {
  if (!isRow(rule) || Object.keys(rule).length !== 3) return null;
  const { key, op, value } = rule;
  if (typeof key !== "string" || !key || key.trim() !== key) return null;
  if (op === "contains") {
    if (typeof value !== "string" || !value.trim()) return null;
    return row => {
      const cell = chartCell(row, key);
      return typeof cell === "string" && cell.includes(value);
    };
  }
  const target = chartNumber(value);
  if (target === null || typeof op !== "string" || !["gt", "gte", "lt", "lte"].includes(op)) return null;
  return row => {
    const number = chartNumber(chartCell(row, key));
    if (number === null) return false;
    if (op === "gte") return number >= target;
    if (op === "gt") return number > target;
    if (op === "lte") return number <= target;
    return number < target;
  };
}

function orderRows(rows: Record<string, unknown>[], rule: Record<string, unknown>) {
  const key = String(rule.key);
  const direction = rule.direction === "desc" ? -1 : 1;
  const rank = (row: Record<string, unknown>) => {
    const value = chartCell(row, key);
    if (value == null || value === "") return null;
    return chartNumber(value) ?? String(value);
  };
  return rows.map(row => ({row, value: rank(row)})).sort(({value:a}, {value:b}) => {
    if (a === b) return 0;
    if (a === null) return 1;
    if (b === null) return -1;
    if (typeof a !== typeof b) return typeof a === "number" ? -direction : direction;
    return a < b ? -direction : direction;
  }).map(item => item.row);
}

export function tableData({ data, config, sample }: Block) {
  const rowOptions = data?.pivotSeries
    ? ["rows", "transposed"].filter(key => Array.isArray(data[key]) && (data[key] as unknown[]).length > 0)
    : chartRowOptions(data, true);
  const labelRows = data && chartCell(data, "label_coverage.rows");
  if (Array.isArray(labelRows)) rowOptions.push("label_coverage.rows");
  const legacyRows = ["items", "rows", String(config.rows ?? "items").trim()];
  for (const key of legacyRows) {
    if (isRow(data?.[key]) && !rowOptions.includes(key)) rowOptions.push(key);
  }
  const configuredRows = String(config.rows ?? "").trim();
  const rowsKey = configuredRows
    || ["items", "rows"].find((key) => rowOptions.includes(key))
    || rowOptions[0]
    || "items";
  const filtered = "row_filter" in config;
  const matches = filtered && !config.nested ? rowFilter(config.row_filter) : null;
  const source = filtered && data && rowsKey.includes(".")
    ? { [rowsKey]: chartCell(data, rowsKey) } : data;
  const rows = chartRows(source, rowsKey);
  const effective = filtered ? (matches ? rows.filter(matches) : []) :
    rows.length || data?.pivotSeries || rowsKey === "label_coverage.rows" ? rows : singleRow(data);
  const fields = fieldKeys(filtered ? rows : effective);
  const raw = config.columns;
  const auto = raw === undefined || (Array.isArray(raw) && !raw.length);
  const calendarLabels = (data?.calendarSeries || data?.rankSeries || data?.scopeSeries) && isRow(data.labels) ? data.labels : {};
  const pivotLabels = data?.pivotSeries && isRow(data.pivotLabels) && isRow(data.pivotLabels[rowsKey]) ? data.pivotLabels[rowsKey] : {};
  const original: Column[] = Array.isArray(raw) ? raw.filter(isColumn) : [];
  const inferred: Column[] = fields.map((key) => ({key, label:String(pivotLabels[key] ?? calendarLabels[key] ?? key)}));
  const known = data?.pivotSeries && isRow(config.pivot_known_columns) ? config.pivot_known_columns[rowsKey] : undefined;
  const pinned = new Set([...original.map(column => column.key), ...(Array.isArray(known) ? known : [])]);
  const columns = auto ? inferred : data?.pivotSeries ? [...original, ...inferred.filter(column => !pinned.has(column.key))] : original;
  const ranking = columns.filter(c => !c.header_hidden || data?.pivotSeries).map(sparkColumn).find(rule => rule?.order === "latest_desc") ?? undefined;
  const order = isRow(config.table_order) && config.table_order.key ? config.table_order : undefined;
  const selectedWindow = tableRankWindow(data, config, matches, sample === true);
  const ordered = selectedWindow?.rows ?? (order ? orderRows(effective, order) : sortSparks(effective, ranking));
  const label = order && (columns.find(c => c.key === order.key)?.label || order.key);
  const orderNote = order ? "按" + label + (order.direction === "desc" ? "降序" : "升序")
    : ranking ? "按趋势末值降序" : "按数据原始顺序";
  return { rowOptions, rowsKey, originalRows: rows, filteredRows: order ? ordered : filtered ? effective : rows,
    rows: ordered, columns, fields, auto, orderNote, rankWindow: selectedWindow, invalidFilter: filtered && !matches };
}
