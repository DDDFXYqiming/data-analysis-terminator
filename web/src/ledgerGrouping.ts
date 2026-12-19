import type { Ledger, LedgerSheet } from "./api";
import { columnLabelFor } from "./ledgerLabels.ts";
import { targetSheets, type LinkedSheets } from "./ledgerSheetBatch.ts";

export function groupingOptions(sheet: LedgerSheet) {
  return [...new Map(sheet.columns.filter(c => c.key.trim()).map(c => [
    c.key.trim(), { value: c.key.trim(), label: c.label.trim() || columnLabelFor(c.key) },
  ])).values()];
}

export function groupKey(sheet: LedgerSheet): string | undefined {
  return typeof sheet.options.group_by === "string" ? sheet.options.group_by : undefined;
}

export function validateGrouping(sheet: LedgerSheet, name: string) {
  if (!("group_by" in sheet.options)) return;
  const key = groupKey(sheet);
  if (sheet.options.nested || sheet.options.table_display === true || !key || key.length > 160 ||
      !groupingOptions(sheet).some(option => option.value === key)) {
    throw new Error(`「${name}」只能按普通工作表已选择的列拆分`);
  }
}

export function groupingChanged(before: Ledger[], after: Ledger[]) {
  const signature = (ledgers: Ledger[]) => targetSheets(ledgers).flatMap(t =>
    "group_by" in t.sheet.options ? [[t.name, groupKey(t.sheet)]] : []);
  return JSON.stringify(signature(before)) !== JSON.stringify(signature(after));
}

export function validateGroupingRoutes(drafts: Ledger[], links: LinkedSheets) {
  for (const t of targetSheets(drafts)) {
    if (groupKey(t.sheet) && links.routed.has(t.name.toLowerCase())) {
      throw new Error(`「${t.name}」仍用于章节台账，解除旧路由后再拆分`);
    }
  }
}
