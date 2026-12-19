/** The single, ordinary row predicate understood by the ledger renderer. */
export const ledgerFilterOperators = [
  { value: "contains", label: "包含文字" },
  { value: "gt", label: "大于（>）" },
  { value: "gte", label: "大于或等于（≥）" },
  { value: "lt", label: "小于（<）" },
  { value: "lte", label: "小于或等于（≤）" },
] as const;

type LedgerFilterOperator = (typeof ledgerFilterOperators)[number]["value"];
export type LedgerRowFilter = { key: string; op: LedgerFilterOperator; value: number | string };
export type LedgerFilterDraft = { key: string; op: LedgerFilterOperator; value: string };

const numeric = /^[+-]?(?:\d+\.?\d*|\.\d+)(?:e[+-]?\d+)?$/i;
const knowsOperator = (value: unknown): value is LedgerFilterOperator =>
  ledgerFilterOperators.some(op => op.value === value);
const advanced = ["nested", "table_view", "business_sample_id", "business_rank", "province_column"];

export function buildLedgerRowFilter({ key, op, value }: LedgerFilterDraft): LedgerRowFilter | null {
  key = key.trim();
  if (!key || !knowsOperator(op)) return null;
  if (op === "contains") return value.trim() ? { key, op, value } : null;
  const text = value.trim();
  // The writer accepts decimal strings. Do not round 16+ digit identifiers or
  // tiny thresholds in JS, or turn a legitimate zero into a blank condition.
  return numeric.test(text) && Number.isFinite(Number(text)) ? { key, op, value: text } : null;
}

export function inspectLedgerRowFilter(options: Record<string, unknown>) {
  const present = Object.prototype.hasOwnProperty.call(options, "row_filter");
  const raw = options.row_filter;
  const unsupportedTable = advanced.some(key => Boolean(options[key]));
  if (!present) return { present, editable: !unsupportedTable };
  if (unsupportedTable || !raw || typeof raw !== "object" || Array.isArray(raw)) {
    return { present, editable: false };
  }
  const { key, op, value } = raw as Record<string, unknown>;
  if (Object.keys(raw).length !== 3 || typeof key !== "string" || key.trim() !== key || !knowsOperator(op) ||
      (typeof value !== "string" && (op === "contains" || typeof value !== "number" ||
        (Number.isInteger(value) && !Number.isSafeInteger(value))))) {
    return { present, editable: false };
  }
  const draft = { key, op, value: String(value) };
  if (!buildLedgerRowFilter(draft)) return { present, editable: false };
  return { present, editable: true, draft };
}

export function withLedgerRowFilter(options: Record<string, unknown>, filter?: LedgerRowFilter) {
  const next = { ...options };
  if (!inspectLedgerRowFilter(next).editable) return next;
  // Confirming a single worksheet's scope must never start using an unrelated
  // fallback result after its condition is removed.
  next.strict_row_source = true;
  if (filter) next.row_filter = filter;
  else delete next.row_filter;
  return next;
}

export function ledgerFilterSummary(options: Record<string, unknown>, nameFor: (key: string) => string) {
  const state = inspectLedgerRowFilter(options);
  if (!state.draft) return state.present ? "保留原筛选（当前表不支持直接编辑）" : "未设置";
  const { key, op, value } = state.draft;
  const operator = ledgerFilterOperators.find(item => item.value === op)?.label;
  return `${nameFor(key)} ${operator} ${op === "contains" ? `“${value}”` : value}`;
}
