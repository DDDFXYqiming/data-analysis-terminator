import type { Ledger, LedgerSheet } from "./api";
import { columnLabelFor } from "./ledgerLabels.ts";
import { commonColumnKeys, targetSheets, type LinkedSheets } from "./ledgerSheetBatch.ts";

export const COMPOSE_MAX_SOURCES = 12;
export const COMPOSE_ROW_KEY = "__composed__";
export const COMPOSE_SOURCE_HEADERS = ["来源工作表", "来源记录数"];
export type DuplicateRows = "keep" | "exact";
export type ComposeOptions = { sources: string[]; duplicates: DuplicateRows };
export type ComposeEdit = ComposeOptions & { title: string; keys: string[]; labels: Record<string, string>; pageRows?: number };

export function compositionOf(sheet: LedgerSheet): ComposeOptions | undefined {
  const value = sheet.options.compose as Partial<ComposeOptions> | undefined;
  if (!value || !Array.isArray(value.sources) || value.sources.some(x => typeof x !== "string") ||
      !["keep", "exact"].includes(value.duplicates ?? "")) return;
  return { sources: value.sources, duplicates: value.duplicates! };
}

export function composeTargets(drafts: Ledger[], links: LinkedSheets) {
  const all = targetSheets(drafts);
  const counts = new Map<string, number>();
  for (const target of all) {
    const key = target.name.toLowerCase();
    counts.set(key, (counts.get(key) ?? 0) + 1);
  }
  return all.map(target => {
    const sheet = target.sheet;
    const key = target.name.toLowerCase();
    const error = counts.get(key)! > 1 ? "工作表名不唯一" : links.routed.has(key) ? "含正文追加段"
      : "compose" in sheet.options ? "已是合并表" : "group_by" in sheet.options ? "动态拆分表"
      : sheet.options.nested ? "嵌套表" : !sheet.rows.trim() || !commonColumnKeys([target]).length ? "未明确行集或字段" : "";
    return { ...target, error };
  });
}

function optionText(v: unknown) { return typeof v === "string" ? v.trim() : ""; }

export function planComposition(drafts: Ledger[], edit: ComposeEdit, links: LinkedSheets, existing?: { li: number; si: number }) {
  const all = composeTargets(drafts, links);
  const old = existing ? all.find(x => x.id === existing.li + ":" + existing.si) : undefined;
  const title = edit.title.trim();
  const lower = title.toLowerCase();
  if (!title || title.length > 31 || /[\\/?*:[\]\u0000-\u001f]|^'|'$/.test(title) || /^目录\d*$| \(续\d+\)$/u.test(title))
    throw new Error("输入有效的 Excel 工作表名，最多 31 个字符，不能使用目录或续表保留名");
  if (all.some(s => s.id !== old?.id && s.name.toLowerCase() === lower) || links.routed.has(lower))
    throw new Error("工作表名称与已配置工作表或正文追加目标重复");
  if (title !== old?.name && (links.checked.has(lower) || (old && links.checked.has(old.name.toLowerCase()))))
    throw new Error("不能占用或改动正文已绑定的核对工作表名称");
  const uniqueSources = [...new Set(edit.sources)];
  if (uniqueSources.length !== edit.sources.length || uniqueSources.length < 2 || uniqueSources.length > COMPOSE_MAX_SOURCES)
    throw new Error(`请选择 2 至 ${COMPOSE_MAX_SOURCES} 张不同的来源工作表`);
  const selected = uniqueSources.map(name => {
    const source = all.find(x => x.name === name);
    if (!source || source.error) throw new Error(`「${name}」不能作来源：${source?.error || "找不到源表"}`);
    return source;
  });
  const common = new Set(commonColumnKeys(selected));
  if (!edit.keys.length || edit.keys.length > 100 || new Set(edit.keys).size !== edit.keys.length ||
      edit.keys.some(k => !common.has(k))) throw new Error("请选择各来源共同且明确的字段，最多 100 项");
  const labels = new Set(COMPOSE_SOURCE_HEADERS);
  const columns = edit.keys.map(key => {
    const raw = selected.map(source => source.sheet.columns.find(c => c.key.trim() === key)!);
    for (const attr of ["unit", "format", "suffix"]) {
      const values = new Set(raw.map(c => optionText(attr === "suffix"
        ? (c.options.number_display as { suffix?: unknown } | undefined)?.suffix : c.options[attr])).filter(Boolean));
      if (values.size > 1) throw new Error(`「${key}」的来源单位或格式声明不一致，请先核清口径`);
    }
    const label = edit.labels[key]?.trim() || raw[0].label.trim() || columnLabelFor(key);
    if (labels.has(label)) throw new Error(`列名「${label}」重复或占用了来源列`);
    labels.add(label);
    return { key, label, options: {} };
  });
  if (edit.pageRows !== undefined && (!Number.isInteger(edit.pageRows) || edit.pageRows < 1 || edit.pageRows > 1_048_575))
    throw new Error("每张最多数据行必须为 1 至 1048575 的整数");
  const options: Record<string, unknown> = { compose: { sources: uniqueSources, duplicates: edit.duplicates } };
  if (edit.pageRows !== undefined) options.page_rows = edit.pageRows;
  const sheet: LedgerSheet = { sheetName: title, rows: COMPOSE_ROW_KEY, columns, options };
  const metric = drafts[Number(selected[0].id.split(":", 1)[0])].metric;
  return { sheet, metric };
}

export function validateComposeDrafts(drafts: Ledger[]) {
  const empty: LinkedSheets = { checked: new Set(), routed: new Set() };
  drafts.forEach((ledger, li) => ledger.sheets.forEach((sheet, si) => {
    if (!("compose" in sheet.options)) return;
    const options = compositionOf(sheet);
    if (!options) throw new Error(`「${sheet.sheetName}」的合并设置格式无效`);
    planComposition(drafts, { ...options, title: sheet.sheetName, keys: sheet.columns.map(c => c.key),
      labels: Object.fromEntries(sheet.columns.map(c => [c.key, c.label])),
      pageRows: sheet.options.page_rows as number | undefined }, empty, { li, si });
  }));
}
