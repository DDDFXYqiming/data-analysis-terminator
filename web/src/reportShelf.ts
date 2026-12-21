import type { ProfileMeta } from "./types";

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

export function shelfRows(profiles: ProfileMeta[], samples: boolean, current: string, search = "") {
  const term = search.trim().toLocaleLowerCase();
  return profiles.filter(p => p.name.startsWith("mock_") === samples &&
    (!term || [p.name, p.description].some(label => label?.toLocaleLowerCase().includes(term))))
    .map(p => ({ ...p, opened: recent(p.name, "open") }))
    .sort((a, b) => Number(b.name === current) - Number(a.name === current) || b.opened - a.opened);
}

export function firstExample(profiles: ProfileMeta[], search: string) {
  const visible = shelfRows(profiles, true, "", search);
  return visible[0]?.name ?? (search ? shelfRows(profiles, true, "")[0]?.name : undefined);
}
