import type { Block } from "./types";

type TableColumn = {
  key?: unknown;
  label?: unknown;
  note?: unknown;
};

function display(value: unknown, limit = 160): string {
  if (typeof value === "boolean" || value == null) return "";
  if (!["string", "number"].includes(typeof value)) return "";
  return String(value).replace(/\s+/g, " ").trim().slice(0, limit);
}

function metaValue(data: any, keys: string[]): string {
  if (!data || typeof data !== "object" || Array.isArray(data)) return "";
  for (const key of keys) {
    const value = display(data[key]);
    if (value) return value;
  }
  return data.payload && typeof data.payload === "object" ? metaValue(data.payload, keys) : "";
}

function rangeBound(value: any): string {
  if (!value || typeof value !== "object") return display(value, 80);
  for (const key of ["value_as_string", "key_as_string", "value", "key"]) {
    const text = display(value[key], 80);
    if (text) return text;
  }
  return "";
}

export function tableMetadataPeriod(data: any): string {
  const explicit = metaValue(data, ["period", "report_period", "month"]);
  if (explicit) return explicit;
  if (!data || typeof data !== "object") return "";
  for (const source of [data, data.payload]) {
    if (!source || typeof source !== "object") continue;
    const start = rangeBound(source.period_min);
    const end = rangeBound(source.period_max);
    if (start && end) return start === end ? start : `${start} 至 ${end}`;
    if (start || end) return start || end;
  }
  return "";
}

function tableContextParts(block: Block, data: any): string[] {
  const cfg = block.config as any;
  const source = display(cfg.source_note) || metaValue(data, ["source_title", "source_name", "source_label"]);
  const period = display(cfg.period_note) || tableMetadataPeriod(data);
  const filter = display(cfg.filter_note) || metaValue(data, ["filter_summary", "filter_label"]);
  return [
    source ? `来源：${source}` : "",
    period ? `统计期：${period}` : "",
    filter ? `筛选口径：${filter}` : "",
  ].filter(Boolean);
}

export function tableContextNote(block: Block, data: any): string {
  return tableContextParts(block, data).join(" · ");
}

function repeatedTableNote(note: unknown, parts: string[]): boolean {
  const normalize = (text: string): string => text.replace(/\s+/g, " ").trim()
    .replace(/\s*[:：]\s*/g, "：").replace(/[。．.]+$/, "").trimEnd();
  if (typeof note !== "string") return false;
  const text = normalize(note).replace(/^注：/, "");
  return Boolean(text && [...parts, parts.join(" · ")].some(part => normalize(part) === text));
}

export function tableNoteIsRepeated(block: Block): boolean {
  return repeatedTableNote(block.config.note, tableContextParts(block, block.data));
}

export function tableNotes(
  block: Block,
  columns: TableColumn[],
  columnNotes: Record<string, string> = {},
  includeSupplement = true,
): string[] {
  const notes: string[] = [];
  const context = tableContextParts(block, block.data);
  if (context.length) notes.push(context.join(" · "));
  const note = display(block.config.note, 400);
  if (includeSupplement && note && !repeatedTableNote(block.config.note, context)) notes.push(`注：${note}`);
  const parts: string[] = [];
  const covered = new Set<string>();
  for (const column of columns) {
    const key = String(column.key ?? "");
    const label = String(column.label ?? key).trim();
    const raw = column.note ?? columnNotes[key] ?? columnNotes[label] ?? "";
    const text = display(raw, 240);
    if (!label || !text || covered.has(label)) continue;
    parts.push(`${label}=${text.replace(/[。；;.]+$/, "")}`);
    covered.add(label);
  }
  if (parts.length) notes.push(`口径：${parts.join("；")}。`);
  return notes;
}
