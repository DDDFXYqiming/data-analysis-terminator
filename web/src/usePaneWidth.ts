import { useCallback, useEffect, useState } from "react";

const DEFAULT_WIDTH = 360;
const MIN_WIDTH = 300;
export const COLLAPSED_WIDTH = 44;
const CENTER_RESERVE = 598;
const OUTLINE_WIDTH = 268;
const SPLITTER_WIDTH = 8;
const COLLAPSE_OVERSHOOT = 40;

const STORAGE_KEY = "terminator.right-pane-width";

function readPreference(): number {
  try {
    const raw = window.localStorage.getItem(STORAGE_KEY);
    const n = raw === null ? NaN : Number(raw);
    if (Number.isFinite(n) && n >= MIN_WIDTH) return n;
  } catch {
  }
  return DEFAULT_WIDTH;
}

export function maxWidthFor(viewportWidth: number, outlineWidth = OUTLINE_WIDTH): number {
  const byPercent = viewportWidth * 0.45;
  const byReserve = viewportWidth - outlineWidth - SPLITTER_WIDTH - CENTER_RESERVE;
  return Math.min(byPercent, byReserve);
}

export function usePaneWidth(expanded: boolean) {
  const [preference, setPreference] = useState<number>(() => readPreference());
  const [live, setLive] = useState<number | null>(null);
  const [viewport, setViewport] = useState<number>(() =>
    typeof window === "undefined" ? 1182 : window.innerWidth,
  );

  const outlineWidth = Math.round(Math.max(248, Math.min(OUTLINE_WIDTH, viewport * 0.2)));
  const maximum = maxWidthFor(viewport, outlineWidth);
  const canSideBySide = maximum >= MIN_WIDTH;

  const capped = Math.min(Math.max(preference, MIN_WIDTH), maximum);
  const width = canSideBySide
    ? Math.min(Math.max(live ?? capped, MIN_WIDTH), maximum)
    : COLLAPSED_WIDTH;

  const applyPreviewVar = useCallback((next: number) => {
    if (typeof document === "undefined") return;
    const body = document.querySelector<HTMLElement>(".app-body");
    if (body) body.style.setProperty("--right-pane-w", `${next}px`);
  }, []);

  useEffect(() => {
    const onResize = () => setViewport(window.innerWidth);
    window.addEventListener("resize", onResize);
    return () => window.removeEventListener("resize", onResize);
  }, []);

  const preview = useCallback(
    (next: number) => {
      const clamped = canSideBySide
        ? Math.min(Math.max(next, MIN_WIDTH), maximum)
        : next;
      applyPreviewVar(clamped);
    },
    [applyPreviewVar, canSideBySide, maximum],
  );
  const endPreview = useCallback(() => {
    const w = canSideBySide
      ? Math.min(Math.max(live ?? capped, MIN_WIDTH), maximum)
      : COLLAPSED_WIDTH;
    applyPreviewVar(w);
    setLive(null);
  }, [applyPreviewVar, canSideBySide, capped, live, maximum]);

  const commit = useCallback((next: number) => {
    const clamped = Math.max(MIN_WIDTH, Math.round(next));
    setLive(null);
    setPreference(clamped);
    try {
      window.localStorage.setItem(STORAGE_KEY, String(clamped));
    } catch {
    }
  }, []);

  const reset = useCallback(() => commit(DEFAULT_WIDTH), [commit]);

  const overlayMax = Math.max(MIN_WIDTH, Math.round(viewport - outlineWidth - 24));
  const overlayWidth = expanded ? Math.min(Math.max(preference, MIN_WIDTH), overlayMax) : COLLAPSED_WIDTH;

  const dockSpace = viewport - outlineWidth - (expanded ? overlayWidth : COLLAPSED_WIDTH) - 32;
  const dockFits = dockSpace >= 160;

  return {
    outlineWidth,
    width: !expanded ? COLLAPSED_WIDTH : canSideBySide ? width : overlayWidth,
    dockFits,
    overlay: !canSideBySide && expanded,
    overlayWidth,
    preference,
    canSideBySide,
    commit,
    preview,
    endPreview,
    reset,
    minWidth: MIN_WIDTH,
    maxWidth: maximum,
    collapseOvershoot: COLLAPSE_OVERSHOOT,
    defaultWidth: DEFAULT_WIDTH,
  };
}
