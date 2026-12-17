import { useCallback, useEffect, useState } from "react";
import { MIN_WIDTH, paneGeometry } from "./paneLayout";

const DEFAULT_WIDTH = 360;
const STORAGE_KEY = "terminator.right-pane-width";

function readPreference(): number {
  try {
    const raw = window.localStorage.getItem(STORAGE_KEY);
    const n = raw === null ? NaN : Number(raw);
    if (Number.isFinite(n) && n >= MIN_WIDTH) return n;
  } catch {
    /* 隐私模式下 localStorage 会抛 —— 用默认值就好，不该因此白屏 */
  }
  return DEFAULT_WIDTH;
}

export function usePaneWidth(expanded: boolean) {
  const [preference, setPreference] = useState(readPreference);
  const [viewport, setViewport] = useState(() =>
    typeof window === "undefined" ? 1182 : window.innerWidth,
  );
  const geometry = paneGeometry(viewport, preference, expanded);
  const { width, maxWidth, canSideBySide } = geometry;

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
      if (canSideBySide) applyPreviewVar(Math.min(Math.max(next, MIN_WIDTH), maxWidth));
    },
    [applyPreviewVar, canSideBySide, maxWidth],
  );
  const endPreview = useCallback(() => applyPreviewVar(width), [applyPreviewVar, width]);
  const commit = useCallback((next: number) => {
    const clamped = Math.max(MIN_WIDTH, Math.round(next));
    preview(clamped);
    setPreference(clamped);
    try {
      window.localStorage.setItem(STORAGE_KEY, String(clamped));
    } catch {
      return;
    }
  }, [preview]);

  return { ...geometry, minWidth: MIN_WIDTH, defaultWidth: DEFAULT_WIDTH, commit, preview, endPreview };
}
