import type { ProfileMeta } from "./types";

export const shelfOrders = {
  opened: "最近打开", saved: "最近保存", drafts: "草稿优先", asc: "名称正序", desc: "名称倒序",
};
export type ShelfOrder = keyof typeof shelfOrders;
export type ShelfPreferences = { order: ShelfOrder; compact: boolean };
const preferenceKey = "dat.home.shelf";

export function readShelfPreferences(): ShelfPreferences {
  try {
    const value = JSON.parse(localStorage.getItem(preferenceKey) || "null");
    if (value && Object.prototype.hasOwnProperty.call(shelfOrders, value.order)) {
      return { order: value.order, compact: value.compact === true };
    }
  } catch { /* Storage may be disabled. */ }
  return { order: "opened", compact: false };
}

export function saveShelfPreferences(value: ShelfPreferences) {
  try { localStorage.setItem(preferenceKey, JSON.stringify(value)); } catch { /* Use session state. */ }
}

export function recordVisit(name: string, kind: "open" | "save") {
  if (!name) return;
  try { localStorage.setItem(`dat.report.${kind}.${name}`, String(Date.now())); } catch {}
}

export function recent(name: string, kind: "open" | "save") {
  try {
    const value = Number(localStorage.getItem(`dat.report.${kind}.${name}`));
    return value > 0 && value <= Date.now() ? value : 0;
  } catch { return 0; }
}

const byName = new Intl.Collator("zh-CN", { numeric: true, sensitivity: "base" });

export function shelfRows(profiles: ProfileMeta[], samples: boolean, current: string, search = "",
  order: ShelfOrder = "opened", hasDraft?: (name: string) => boolean) {
  const term = search.trim().toLocaleLowerCase();
  const rows = profiles.filter(p => p.name.startsWith("mock_") === samples &&
    (!term || [p.name, p.description].some(label => label?.toLocaleLowerCase().includes(term))))
    .map(p => ({ ...p, opened: recent(p.name, "open"), touched: recent(p.name, "save"), hasDraft: !!hasDraft?.(p.name) }));
  return rows.sort((a, b) => {
    if (!samples) {
      if (order === "asc" || order === "desc") {
        const result = byName.compare(a.description || a.name, b.description || b.name) || byName.compare(a.name, b.name);
        return order === "asc" ? result : -result;
      }
      if (order === "saved") return b.touched - a.touched || b.opened - a.opened;
      if (order === "drafts" && a.hasDraft !== b.hasDraft) return a.hasDraft ? -1 : 1;
    }
    return Number(b.name === current) - Number(a.name === current) || b.opened - a.opened;
  });
}

export function firstExample(profiles: ProfileMeta[], search: string) {
  const visible = shelfRows(profiles, true, "", search);
  return visible[0]?.name ?? (search ? shelfRows(profiles, true, "")[0]?.name : undefined);
}

// Measure the remaining space below the masthead, including any draft notice.
export function shelfLayout(height: number, columns: number, count: number, samples: boolean, compact: boolean) {
  const total = Math.ceil(count / columns);
  const limit = Math.floor(height / (samples ? 50 : compact ? 56 : 73));
  const target = samples ? 9 : compact ? limit : Math.round(height / 87);
  const rows = Math.max(1, Math.min(target, limit));
  // Fit one extra row if it would be the only row offscreen and is still legible.
  const visible = total === rows + 1 && total <= limit ? total : rows;
  return { columns, visible, last: Math.max(0, total - visible), step: height / visible };
}
