import { useCallback, useEffect, useState } from "react";

const DEFAULT_WIDTH = 360;
/** 最小宽度。再窄就看不清属性名了。 */
const MIN_WIDTH = 300;
/** 收起后的竖条宽度。与 CSS 的 `.pane-inspector-empty` 一致。 */
export const COLLAPSED_WIDTH = 44;
const CENTER_RESERVE = 598;
/** 左栏固定占位（`.pane-outline` 的 248px）。 */
const OUTLINE_WIDTH = 248;
/** 分隔线自身宽度。 */
const SPLITTER_WIDTH = 8;
/** 拖到最小宽度之后再往右拖这么多，提示可以收起。 */
const COLLAPSE_OVERSHOOT = 40;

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

/** 给定窗口宽度，这一屏最多能把右栏给到多宽。 */
export function maxWidthFor(viewportWidth: number): number {
  const byPercent = viewportWidth * 0.45;
  const byReserve = viewportWidth - OUTLINE_WIDTH - SPLITTER_WIDTH - CENTER_RESERVE;
  return Math.min(byPercent, byReserve);
}

export function usePaneWidth(expanded: boolean) {
  const [preference, setPreference] = useState<number>(() => readPreference());
  /**
   * 拖动中的临时宽度。`null` = 没在拖，用偏好算出来的值。
   *
   * 为什么要单开一个 state 而不是直接改 preference：拖动中不能写偏好
   * （那样窗口变窄时的「临时夹紧」会被误记成用户的选择），但界面得跟手。
   */
  const [live, setLive] = useState<number | null>(null);
  const [viewport, setViewport] = useState<number>(() =>
    typeof window === "undefined" ? 1182 : window.innerWidth,
  );

  /**
   * 中栏太窄时退出并排。
   *
   * 判据是「上限还够不够 MIN_WIDTH」—— 不是「窗口小于某个数」。
   * 写成固定阈值的话，左栏改宽度或者中栏预留变了就会不同步。
   */
  const canSideBySide = maxWidthFor(viewport) >= MIN_WIDTH;

  /** 实际宽度：拖动中用临时值，否则偏好夹在当前上限内。 */
  const capped = Math.min(Math.max(preference, MIN_WIDTH), maxWidthFor(viewport));
  const width = canSideBySide
    ? Math.min(Math.max(live ?? capped, MIN_WIDTH), maxWidthFor(viewport))
    : COLLAPSED_WIDTH;

  useEffect(() => {
    const onResize = () => setViewport(window.innerWidth);
    window.addEventListener("resize", onResize);
    return () => window.removeEventListener("resize", onResize);
  }, []);

  /** 拖动中的实时预览。只改显示，不落盘。 */
  const preview = useCallback((next: number) => setLive(next), []);
  /** 结束预览，回到偏好（取消或收起时用）。 */
  const endPreview = useCallback(() => setLive(null), []);

  /** 写偏好。只在「用户明确定了这个宽度」时调 —— 拖拽松手、双击复位、方向键。 */
  const commit = useCallback((next: number) => {
    const clamped = Math.max(MIN_WIDTH, Math.round(next));
    setLive(null);
    setPreference(clamped);
    try {
      window.localStorage.setItem(STORAGE_KEY, String(clamped));
    } catch {
      /* 存不下就只留内存态，不影响本次使用 */
    }
  }, []);

  const reset = useCallback(() => commit(DEFAULT_WIDTH), [commit]);

  const overlayMax = Math.max(MIN_WIDTH, Math.round(viewport - OUTLINE_WIDTH - 24));
  const overlayWidth = expanded ? Math.min(Math.max(preference, MIN_WIDTH), overlayMax) : COLLAPSED_WIDTH;

  const dockSpace = viewport - OUTLINE_WIDTH - (expanded ? overlayWidth : COLLAPSED_WIDTH) - 32;
  const dockFits = dockSpace >= 160;

  return {
    width: expanded && canSideBySide ? width : canSideBySide ? COLLAPSED_WIDTH : overlayWidth,
    dockFits,
    /**
     * 这一屏该用覆盖式面板吗。
     *
     * `true` 时右栏 `position: absolute` 浮在中栏上，中栏拿到整份宽度 ——
     * 窄屏下把中栏挤到 598 以下仍然是「放不下」，覆盖是唯一能既看到正文
     * 又看到右栏的办法。
     */
    overlay: !canSideBySide && expanded,
    overlayWidth,
    preference,
    canSideBySide,
    commit,
    preview,
    endPreview,
    reset,
    minWidth: MIN_WIDTH,
    maxWidth: maxWidthFor(viewport),
    collapseOvershoot: COLLAPSE_OVERSHOOT,
    defaultWidth: DEFAULT_WIDTH,
  };
}
