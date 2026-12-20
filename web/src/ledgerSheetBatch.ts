import { hasLedgerRoute } from "./blockTransfer.ts";
import type { Ledger, LedgerColumn, LedgerSheet } from "./api";
import { columnLabelFor } from "./ledgerLabels.ts";

export type Move = "keep" | "first" | "last";
export type BatchChange = {
  selected: string[];
  prefix: string;
  sequence?: number;
  sheetMove: Move;
  column?: { key: string; label: string; move: Move };
};

export type LinkedSheets = { checked: Set<string>; routed: Set<string>; composed?: Set<string> };
export type SheetTarget = { id: string; ledger: string; name: string; position: number; sheet: LedgerSheet };

const nameKey = (name: string) => name.toLowerCase();
const record = (v: unknown): Record<string, unknown> | undefined =>
  v !== null && typeof v === "object" && !Array.isArray(v) ? v as Record<string, unknown> : undefined;
const text = (x: unknown) => typeof x === "string" ? x.trim() : "";
const limitName = (name: string) => Array.from(name).slice(0, 31).join("");
const displayLabel = (column: LedgerColumn) => text(column.label) || columnLabelFor(column.key);
// The #732 readback supports literal, unique plain column labels.
const verifiableLabel = (label: string) => label.length > 0 && !Array.from(label).some(char =>
  "<>|*_".includes(char) || [13, 10, 92, 96].includes(char.charCodeAt(0)));

export function sheetName(ledger: Ledger, sheet: LedgerSheet): string {
  return limitName(text(sheet.sheetName) || text(sheet.options.title) || ledger.key.trim());
}

export function linkedSheets(render: unknown, bodyDrafts?: Record<string, unknown>, ledgerDrafts?: Ledger[]): LinkedSheets {
  const result: LinkedSheets = { checked: new Set(), routed: new Set() };
  function visit(blocks: unknown) {
    if (!Array.isArray(blocks)) return;
    for (const item of blocks) {
      const block = record(item);
      if (!block) continue;
      const cfg = record(block.config) ?? block;
      if (cfg.delivery_mode === "hidden") continue;
      if (block.type === "row") {
        visit(block.children ?? cfg.blocks);
        continue;
      }
      const check = text(cfg.verify_with_ledger);
      if (!cfg.ledger_only && check) result.checked.add(nameKey(check));
      const route = text(cfg.ledger_sheet);
      if (hasLedgerRoute(cfg) && route) result.routed.add(nameKey(limitName(route)));
    }
  }
  const templates = record(record(render)?.content_templates);
  for (const section of Object.values(record(templates?.sections) ?? {})) {
    visit(record(section)?.blocks);
  }
  for (const blocks of Object.values(bodyDrafts ?? {})) visit(blocks);
  result.composed = new Set();
  for (const { sheet } of targetSheets(ledgerDrafts ?? [])) {
    const names = record(sheet.options.compose)?.sources;
    if (Array.isArray(names)) for (const name of names) if (typeof name === "string") result.composed.add(nameKey(name));
  }
  return result;
}

export function targetSheets(ledgers: Ledger[]): SheetTarget[] {
  return ledgers.flatMap((ledger, li) => ledger.sheets.map((sheet, si) => ({
    id: li + ":" + si, ledger: ledger.key, name: sheetName(ledger, sheet), position: si + 1, sheet,
  })));
}

export function commonColumnKeys(targets: SheetTarget[]): string[] {
  if (!targets.length) return [];
  const keys = targets[0].sheet.columns.map(c => c.key.trim()).filter(Boolean);
  return [...new Set(keys)].filter(key => targets.every(target => !target.sheet.options.nested
    && target.sheet.columns.filter(c => c.key.trim() === key).length === 1));
}

function protectedName(name: string, links: LinkedSheets) {
  if (links.checked.has(nameKey(name))) return "正文的成品核对绑定";
  if (links.routed.has(nameKey(name))) return "正文的仅台账追加";
  if (links.composed?.has(nameKey(name))) return "另一张合并工作表的来源";
  return "";
}

function checkNewName(name: string) {
  if (!name || name.length > 31 || /[\\/?*:[\]\u0000-\u001f]|^'|'$/.test(name)) {
    throw new Error(`工作表名「${name}」不符合 Excel 规则，最多 31 个字符，不能含非法符号`);
  }
  if (/^目录\d*$| \(续\d+\)$/u.test(name)) {
    throw new Error(`「${name}」为目录或续表保留名称，请换一个名字`);
  }
}

type NameCounts = Map<string, number>;
const counts = (names: string[]) => names.reduce<NameCounts>((m, name) => m.set(name, (m.get(name) ?? 0) + 1), new Map());

export function sheetNamesChanged(before: Ledger[], after: Ledger[]) {
  const a = counts(targetSheets(before).map(s => s.name));
  const b = counts(targetSheets(after).map(s => s.name));
  return a.size !== b.size || [...a].some(([name, count]) => b.get(name) !== count);
}

export function linkedWorksheetShapeChanged(before: Ledger[], after: Ledger[]) {
  if (sheetNamesChanged(before, after)) return true;
  const signatures = (ledgers: Ledger[]) => new Map(targetSheets(ledgers).map(s => [s.name,
    JSON.stringify(s.sheet.columns.map(c => [c.key, displayLabel(c)]))]));
  const a = signatures(before);
  return [...signatures(after)].some(([name, columns]) => a.get(name) !== columns);
}

/** Revalidate persisted references just before issuing a save, including recovered drafts. */
export function validateLinkedSheetNames(before: Ledger[], after: Ledger[], links: LinkedSheets) {
  const a = counts(targetSheets(before).map(s => s.name));
  const b = counts(targetSheets(after).map(s => s.name));
  for (const [name, n] of a) {
    const role = protectedName(name, links);
    if ((b.get(name) ?? 0) < n && role) {
      throw new Error(`「${name}」用于${role}，先保留该工作表名称`);
    }
  }
  const columnsBefore = new Map(targetSheets(before).map(t => [t.name, new Map(t.sheet.columns.map(c => [c.key, displayLabel(c)]))]));
  for (const t of targetSheets(after)) {
    const previous = columnsBefore.get(t.name);
    if (!links.checked.has(nameKey(t.name)) || !previous) continue;
    const labels = counts(t.sheet.columns.map(displayLabel));
    for (const c of t.sheet.columns) {
      const label = displayLabel(c);
      if (previous.get(c.key) !== label && (!verifiableLabel(label) || (labels.get(label) ?? 0) > 1)) {
        throw new Error(`「${t.name}」用于成品核对，列名需为不重复的普通文本`);
      }
    }
  }
  const renamedOrRemoved = [...a].some(([name, n]) => (b.get(name) ?? 0) < n);
  const beforeKeys = counts(targetSheets(before).map(s => nameKey(s.name)));
  const afterKeys = counts(targetSheets(after).map(s => nameKey(s.name)));
  for (const [name, n] of b) {
    if (n <= (a.get(name) ?? 0)) continue;
    // Manual editing has historically accepted legacy names; only a new
    // collision added to the draft is rejected, not unrelated old ones.
    const key = nameKey(name);
    if ((afterKeys.get(key) ?? 0) > 1 && (afterKeys.get(key) ?? 0) > (beforeKeys.get(key) ?? 0)) {
      throw new Error(`工作表名「${name}」与其他工作表重复`);
    }
    if (renamedOrRemoved && links.routed.has(key) && (a.get(name) ?? 0) === 0) {
      throw new Error(`「${name}」已被正文用作仅台账目标，不能把其他工作表改成这个名字`);
    }
  }
}

export type ChangePreview = {
  id: string; ledger: string; before: string; name: string;
  oldPosition: number; position: number; column?: { key: string; before: string; label: string; position: number };
};

function changedColumn(sheet: LedgerSheet, setting: NonNullable<BatchChange["column"]>, name: string) {
  if (sheet.options.nested) throw new Error(`「${name}」是嵌套表，不能批量修改普通列`);
  const matching = sheet.columns.map((c, index) => ({ c, index })).filter(({ c }) => c.key.trim() === setting.key);
  if (matching.length !== 1) throw new Error(`「${name}」缺少唯一的字段「${setting.key}」`);
  const [{ c, index }] = matching;
  const label = text(setting.label);
  if (label && sheet.columns.some((col, ci) => ci !== index && displayLabel(col) === label)) {
    throw new Error(`「${name}」里已有列名「${label}」`);
  }
  let columns: LedgerColumn[] = sheet.columns;
  const to = setting.move === "first" ? 0 : setting.move === "last" ? columns.length - 1 : index;
  if (to !== index || (label && label !== c.label)) {
    columns = columns.slice();
    columns.splice(index, 1);
    columns.splice(to, 0, label ? { ...c, label } : c);
  }
  return { columns, column: { key: setting.key, before: displayLabel(c), label: label || displayLabel(c), position: to + 1 } };
}

/** Build the full replacement once. Inputs and their options are never mutated. */
export function planSheetBatch(ledgers: Ledger[], change: BatchChange, links: LinkedSheets) {
  const selected = new Set(change.selected);
  const targets = targetSheets(ledgers).filter(s => selected.has(s.id));
  if (!targets.length || targets.length !== selected.size) throw new Error("请重新选择要编排的工作表");
  const prefix = text(change.prefix);
  if (change.sequence !== undefined && (!Number.isSafeInteger(change.sequence) || change.sequence < 1 ||
      change.sequence + targets.length - 1 > 9999)) throw new Error("序号必须在 1 至 9999 之间");
  const columnChange = change.column && (text(change.column.label) || change.column.move !== "keep")
    ? change.column : undefined;
  const wantRename = Boolean(prefix || change.sequence !== undefined);
  const newNames = new Map<string, string>();
  const touchedNames = new Set<string>();
  const plannedSheets = new Map<string, LedgerSheet>();
  const preview = new Map<string, ChangePreview>();
  const width = change.sequence === undefined ? 0 : Math.max(2, String(change.sequence + targets.length - 1).length);
  const originalNames = targetSheets(ledgers);
  for (let i = 0; i < targets.length; i++) {
    const t = targets[i];
    const number = change.sequence === undefined ? "" : String(change.sequence + i).padStart(width, "0");
    const name = wantRename ? [prefix, number, t.name].filter(Boolean).join(" ") : t.name;
    if (name !== t.name) {
      const locked = protectedName(t.name, links);
      if (locked) throw new Error(`「${t.name}」用于${locked}，不可改名`);
      checkNewName(name);
      if (links.routed.has(nameKey(name))) throw new Error(`「${name}」已被正文用作仅台账目标`);
      newNames.set(t.id, name);
      touchedNames.add(nameKey(name));
    }
    if (columnChange && text(columnChange.label) && links.checked.has(nameKey(t.name))
        && !verifiableLabel(text(columnChange.label))) {
      throw new Error(`「${t.name}」用于成品核对，列名需为普通文本`);
    }
    const column = columnChange ? changedColumn(t.sheet, columnChange, t.name) : undefined;
    const changed = name !== t.name || (column && column.columns !== t.sheet.columns);
    plannedSheets.set(t.id, changed ? {
      ...t.sheet, sheetName: name === t.name ? t.sheet.sheetName : name,
      columns: column?.columns ?? t.sheet.columns,
    } : t.sheet);
    preview.set(t.id, { id: t.id, ledger: t.ledger, before: t.name, name,
      oldPosition: t.position, position: t.position, column: column?.column });
  }
  const proposedNames = counts(originalNames.map(item => nameKey(newNames.get(item.id) ?? item.name)));
  for (const name of touchedNames) {
    if ((proposedNames.get(name) ?? 0) > 1) {
      const collision = originalNames.find(item => nameKey(newNames.get(item.id) ?? item.name) === name)!;
      throw new Error(`工作表名「${newNames.get(collision.id) ?? collision.name}」与其他工作表重复`);
    }
  }

  let changed = false;
  const drafts = ledgers.map((ledger, li) => {
    const indexed = ledger.sheets.map((sheet, si) => ({ id: li + ":" + si, sheet }));
    const chosen = indexed.filter(item => selected.has(item.id));
    const remaining = indexed.filter(item => !selected.has(item.id));
    const order = change.sheetMove === "first" ? [...chosen, ...remaining]
      : change.sheetMove === "last" ? [...remaining, ...chosen] : indexed;
    const sheets = order.map((item, index) => {
      const entry = preview.get(item.id);
      if (entry) entry.position = index + 1;
      return plannedSheets.get(item.id) ?? item.sheet;
    });
    if (sheets.every((sheet, index) => ledger.sheets[index] === sheet)) return ledger;
    changed = true;
    return { ...ledger, sheets };
  });
  return { drafts: changed ? drafts : ledgers, changed, preview: targets.map(t => preview.get(t.id)!) };
}
