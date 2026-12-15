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
export function maxWidthFor(viewportWidth: number, outlineWidth = OUTLINE_WIDTH): number {
  const byPercent = viewportWidth * 0.45;
  const byReserve = viewportWidth - outlineWidth - SPLITTER_WIDTH - CENTER_RESERVE;
  return Math.min(byPercent, byReserve);
}

export function usePaneWidth(expanded: boolean, reading = false) {
  const [preference, setPreference] = useState<number>(() => readPreference());
  /**
   * 拖动中的临时宽度。
   *
   * #105：拖动预览不走 React state —— 每帧 setState 会让整棵 App 树（上千节点、
   * 几十个 useState）60fps 全量重渲染，拖动直接卡死。
   * 改为 `preview()` 直接写 `.app-body` 上的 `--right-pane-w` CSS 变量（右栏宽度、
   * 缩放坞偏移都从它派生），松手时 `commit()` 一次性落 state + 写偏好。
   * 这里仍保留一个 state 只在「commit 时确实需要重渲染」用 —— 但拖动过程不碰它。
   *
   * `null` = 没在拖，用偏好算出来的值。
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
  const outlineWidth = reading ? Math.round(Math.max(206, Math.min(248, viewport * 0.18))) : OUTLINE_WIDTH;
  const maximum = maxWidthFor(viewport, outlineWidth);
  const canSideBySide = maximum >= MIN_WIDTH;

  /** 实际宽度：拖动中用临时值，否则偏好夹在当前上限内。 */
  const capped = Math.min(Math.max(preference, MIN_WIDTH), maximum);
  const width = canSideBySide
    ? Math.min(Math.max(live ?? capped, MIN_WIDTH), maximum)
    : COLLAPSED_WIDTH;

  /**
   * #105：拖动预览直接改 CSS 变量，不触发 React 重渲染。
   * 变量挂在 `.app-body` 上（App.tsx 的 style 里），所有读 `--right-pane-w`
   * 的地方（`.pane-inspector` 宽度、`.zoom-dock` 偏移）立即跟着变。
   */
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

  /** 拖动中的实时预览。只改 CSS 变量，不落盘，不触发 React 渲染（#105）。 */
  const preview = useCallback(
    (next: number) => {
      const clamped = canSideBySide
        ? Math.min(Math.max(next, MIN_WIDTH), maximum)
        : next;
      applyPreviewVar(clamped);
    },
    [applyPreviewVar, canSideBySide, maximum],
  );
  /**
   * 结束预览，回到当前 state 算出来的宽度。
   * 取消（Esc/失焦）或收起时用 —— 把被 preview 改掉的 CSS 变量写回 state 值。
   */
  const endPreview = useCallback(() => {
    const w = canSideBySide
      ? Math.min(Math.max(live ?? capped, MIN_WIDTH), maximum)
      : COLLAPSED_WIDTH;
    applyPreviewVar(w);
    setLive(null);
  }, [applyPreviewVar, canSideBySide, capped, live, maximum]);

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

  const overlayMax = Math.max(MIN_WIDTH, Math.round(viewport - outlineWidth - 24));
  const overlayWidth = expanded ? Math.min(Math.max(preference, MIN_WIDTH), overlayMax) : COLLAPSED_WIDTH;

  const collapsed = reading ? 0 : COLLAPSED_WIDTH;
  const dockSpace = viewport - outlineWidth - (expanded ? overlayWidth : collapsed) - 32;
  const dockFits = dockSpace >= 160;

  return {
    outlineWidth,
    width: !expanded ? collapsed : canSideBySide ? width : overlayWidth,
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
    maxWidth: maximum,
    collapseOvershoot: COLLAPSE_OVERSHOOT,
    defaultWidth: DEFAULT_WIDTH,
  };
}
