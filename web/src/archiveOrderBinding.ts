import type { Block } from "./types";

export const ARCHIVE_ORDER_COUNT = "history_order_conversion";
export const ARCHIVE_ORDER_RATE = "history_complaint_pct";
export const ARCHIVE_ORDER_BINDING_INVALID = "绑定已失效，请重新核对";
export const ARCHIVE_ORDER_BINDING_UNAVAILABLE = "等待同版真实结果";

export type OrderBindingField = "rate" | "valid" | "complaints";
type TokenRule = { metric: string; field: OrderBindingField; key: string; percentagePoints?: boolean };
export const orderBindingLabel: Record<OrderBindingField, string> = {
  rate: "投诉率",
  valid: "有效订单",
  complaints: "投诉订单",
};
const rules = new Map<string, TokenRule>([
  ["rate:pct", { metric: ARCHIVE_ORDER_COUNT, field: "rate", key: "rate", percentagePoints: true }],
  ["shown", { metric: ARCHIVE_ORDER_RATE, field: "rate", key: "shown" }],
  ["baseObjects", { metric: ARCHIVE_ORDER_COUNT, field: "valid", key: "baseObjects" }],
  ["convertedObjects", { metric: ARCHIVE_ORDER_COUNT, field: "complaints", key: "convertedObjects" }],
]);
const tokenPattern = /\{([A-Za-z_][A-Za-z0-9_.]*(?::pct)?)\}/g;
type BindingPart =
  | { index: number; text: string; state: "literal" | "other" }
  | { index: number; text: string; state: "invalid" | "waiting"; field: OrderBindingField }
  | { index: number; text: string; state: "ready"; field: OrderBindingField; amount: number };
type BindingBlock = Pick<Block, "type" | "metric" | "config" | "data" | "sample">;

function resolveOrderBinding(value: unknown, rule: TokenRule): { text: string; amount: number } | null {
  if (typeof value !== "string" && typeof value !== "number") return null;
  const raw = String(value).trim();
  const count = /^(?:0|[1-9]\d*|[1-9]\d{0,2}(?:,\d{3})+)$/;
  const rate = /^\d+(?:\.\d+)?\s*[%％]$/;
  const fraction = /^\d+(?:\.\d+)?$/;
  if (!(rule.percentagePoints ? fraction : rule.field === "rate" ? rate : count).test(raw)) return null;
  const amount = Number(raw.replace(/[,\s%％]/g, ""));
  if (!Number.isFinite(amount) || amount < 0 || (rule.field === "rate" ? amount > 100 : !Number.isSafeInteger(amount))) return null;
  const text = rule.percentagePoints ? amount.toFixed(2) + "%" : raw;
  return { text, amount: rule.percentagePoints ? Number(text.slice(0, -1)) : amount };
}

/**
 * Only a verified archive editor may call this. Do not infer a binding from a
 * display name, a manually typed number, or a same-named generic placeholder.
 */
export function archiveOrderBinding(block: BindingBlock, knownMetricIds?: ReadonlySet<string>): BindingPart[] | null {
  const text = String(block.config?.text ?? "");
  const scope = (block.type === "template" || block.type === "text")
    && ([ARCHIVE_ORDER_COUNT, ARCHIVE_ORDER_RATE].includes(block.metric) || text.includes("{rate:pct}"));
  if (!scope) return null;
  const parts: BindingPart[] = [];
  let pos = 0;
  for (const match of text.matchAll(tokenPattern)) {
    const [token, key] = match;
    const index = match.index;
    parts.push({ index: pos, text: text.slice(pos, index), state: "literal" });
    const rule = rules.get(key);
    if (!rule) {
      parts.push({ index, text: token, state: "other" });
    } else if (rule.metric !== block.metric || knownMetricIds && !knownMetricIds.has(rule.metric)) {
      parts.push({ index, text: ARCHIVE_ORDER_BINDING_INVALID, field: rule.field, state: "invalid" });
    } else if (block.sample || block.data == null || "_error" in block.data) {
      parts.push({ index, text: ARCHIVE_ORDER_BINDING_UNAVAILABLE, field: rule.field, state: "waiting" });
    } else {
      const bound = resolveOrderBinding(block.data[rule.key], rule);
      parts.push(bound
        ? { index, ...bound, state: "ready", field: rule.field }
        : { index, text: ARCHIVE_ORDER_BINDING_INVALID, field: rule.field, state: "invalid" });
    }
    pos = index + token.length;
  }
  if (!parts.some(part => "field" in part)) return null;
  parts.push({ index: pos, text: text.slice(pos), state: "literal" });
  return parts;
}

export type OrderNumberSpan = { start: number; text: string };
export type StoredOrderNumberBinding = OrderNumberSpan & {
  month: string;
  store: string;
  field: OrderBindingField;
  datasetVersion: number;
  valid: number;
  complaints: number;
};

export type SavedOrderNumberBinding = StoredOrderNumberBinding & { textSignature: string };

/** Detect edited prose; the server must still validate the selected live scope. */
export function boundTextSignature(text: string): string {
  let stamp = 2166136261;
  for (let i=0;i<text.length;i++) stamp=Math.imul(stamp^text.charCodeAt(i),16777619);
  return text.length+":"+(stamp>>>0).toString(16);
}

export function orderNumberAmount(text: string, field: OrderBindingField): number | null {
  return resolveOrderBinding(text,{field,metric:"",key:""})?.amount ?? null;
}

export function orderNumberSpans(text: string): OrderNumberSpan[] {
  const matches = text.matchAll(/(?<![\d.,])\d(?:\d|,\d{3})*(?:\.\d+)?(?:[%％])?(?![\d.])/g);
  return [...matches].map(m=>({start:m.index,text:m[0]}));
}

function unsigned(value: unknown): value is number {
  return typeof value === "number" && Number.isSafeInteger(value) && value >= 0;
}

export function storedOrderNumber(block: BindingBlock): {
  binding: StoredOrderNumberBinding | null; attached: boolean;
} {
  const value = block.config?.archive_order_number;
  if (block.type !== "text" || value === undefined || value === null) return {binding:null,attached:false};
  const invalid = {binding:null,attached:true};
  if (typeof value !== "object") return invalid;
  const b = value as Partial<SavedOrderNumberBinding>;
  const original=String(block.config.text ?? "");
  if (b.textSignature!==boundTextSignature(original)) return invalid;
  if (!unsigned(b.start) || !unsigned(b.datasetVersion) || !unsigned(b.valid) || !unsigned(b.complaints)
    || b.complaints > b.valid || typeof b.text !== "string" || typeof b.month !== "string"
    || !/^\d{4}-(0[1-9]|1[0-2])$/.test(b.month) || typeof b.store !== "string" || !/^[a-f0-9]{32}$/.test(b.store)
    || !b.field || !Object.prototype.hasOwnProperty.call(orderBindingLabel,b.field) || orderNumberAmount(b.text,b.field)===null) return invalid;
  if (!orderNumberSpans(original).some(span=>span.start===b.start && span.text===b.text)) return invalid;
  return {binding:b as StoredOrderNumberBinding,attached:true};
}
