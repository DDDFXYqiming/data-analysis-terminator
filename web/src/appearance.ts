import { useSyncExternalStore } from "react";
import { skins, type Skin } from "./palette";

type Appearance = { skin: Skin; frost: boolean; temporary: boolean };
const key = "dat:appearance:v1";
const listeners = new Set<() => void>();
const defaults: Appearance = { skin: "sky", frost: true, temporary: false };

function read(): Appearance {
  try {
    const data = JSON.parse(localStorage.getItem(key) ?? "null");
    return {
      skin: typeof data?.skin === "string" && Object.prototype.hasOwnProperty.call(skins, data.skin) ? data.skin : "sky",
      frost: data?.frost !== false,
      temporary: false,
    };
  } catch {
    return defaults;
  }
}

let current = read();
function notify(value: Appearance) {
  current = value;
  listeners.forEach(listener => listener());
}
function sync(event: StorageEvent) {
  if (event.key === key || event.key === null) notify(read());
}
function subscribe(listener: () => void) {
  if (!listeners.size) window.addEventListener("storage", sync);
  listeners.add(listener);
  return () => {
    listeners.delete(listener);
    if (!listeners.size) window.removeEventListener("storage", sync);
  };
}
export function useAppearance() {
  return useSyncExternalStore(subscribe, () => current);
}
export function setAppearance(change: Partial<Pick<Appearance, "skin" | "frost">>) {
  const { skin, frost } = { ...current, ...change };
  let temporary = false;
  try { localStorage.setItem(key, JSON.stringify({ skin, frost })); }
  catch { temporary = true; }
  notify({ skin, frost, temporary });
}
