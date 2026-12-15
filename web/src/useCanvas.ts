import { useEffect, useMemo, useRef, useState } from "react";

export function useCanvas(visible: boolean) {
  /**
   * 画布缩放。
   *
   * `fit` = 按可用宽度自动缩放到能看全，`1` = 100% 像素保真。
   * 用 CSS `zoom` 而不是 `transform: scale()` —— zoom 会参与布局，
   * 缩放后不溢出、滚动条按实际内容算。
   *
   * #18：默认 100%（像素保真），不再默认「适宽」——「适宽」在窄栏下把纸缩得很小，
   * 用户不知道为什么纸小。想看全貌可以点「适宽」。
   */
  const [canvasZoom, setCanvasZoom] = useState<number | "fit">(1);

  /** 缩放边界与步长。上下限跟控件绑在一起，别散落在 JSX 里。 */
  const ZOOM_MIN = 0.5;
  const ZOOM_MAX = 2;
  const ZOOM_STEP = 0.1;

  /** 按步长增减并夹到边界内。`effectiveZoom` 可能是「适宽」算出来的值，所以先取当前值再加。 */
  const stepZoom = (current: number, delta: number) =>
    Math.min(ZOOM_MAX, Math.max(ZOOM_MIN, Math.round((current + delta) * 100) / 100));
  const scrollRef = useRef<HTMLDivElement>(null);
  /**
   * 「适宽」档需要知道画布可用宽度。
   *
   * 报告纸的设计宽度是 1180（与 html_report.py 的 .shell 一致）。
   * 画布比它窄时按比例缩下去；比它宽就保持 100%，不放大 ——
   * 放大只会让字发虚，用户想看细节应该切 100%。
   */
  const [canvasBox, setCanvasBox] = useState({ w: 1180, h: 600 });
  useEffect(() => {
    const el = scrollRef.current;
    if (!visible || !el) return;
    /*
     * #105：只有「适宽」档才需要画布尺寸 —— 100%/缩放档下 `effectiveZoom` 直接用
     * `canvasZoom`，canvasBox 根本不参与。拖动右栏分隔条时 `.pane-center` 的宽度
     * 每帧都在变，若在这里无条件 setState，就会每帧重渲染整棵 App 树（和
     * usePaneWidth 的 setLive 同一个病）。所以非 fit 档不观察、不 setState。
     */
    if (canvasZoom !== "fit") return;
    const measure = () =>
      setCanvasBox((prev) =>
        prev.w === el.clientWidth && prev.h === el.clientHeight
          ? prev
          : { w: el.clientWidth, h: el.clientHeight },
      );
    const ro = new ResizeObserver(measure);
    ro.observe(el);
    measure();
    return () => ro.disconnect();
  }, [visible, canvasZoom]);

  /**
   * 实际缩放系数。
   *
   * 报告纸设计宽 1180，`.pane-center` 左右各 40 padding。
   *
   * `fit` 档要同时看宽和高 —— 只按宽算的话，1234px 的画布几乎不缩，
   * 而 420px 的图加上章节头/块标签仍然会超出 564px 的可视高，图被切掉一截。
   * 所以取两个约束里更小的那个：既铺满宽度，又保证一张图能看全。
   *
   * 常量说明：
   *   195 ≈ 章节头 85 + 块标签 110，图上方的固定开销
   *   420 是 chart-frame 的设计高（html_report.py 的默认档）
   */
  const PAPER_WIDTH = 1180;
  const CHART_BLOCK_OVERHEAD = 195;
  const CHART_DESIGN_HEIGHT = 420;

  const effectiveZoom = useMemo(() => {
    if (canvasZoom !== "fit") return canvasZoom;

    const usableW = canvasBox.w;
    if (usableW <= 0) return 1;
    const byWidth = usableW / PAPER_WIDTH;

    /*
     * 高度约束：一个「章节头 + 块标签 + 一张图」的内容块总高约
     * CHART_BLOCK_OVERHEAD + CHART_DESIGN_HEIGHT，缩放后要能塞进可视高。
     *
     * 同理，`clientHeight` 已经是扣过 padding 的高度，不再减 28 / 96。
     */
    const usableH = canvasBox.h;
    const contentH = CHART_BLOCK_OVERHEAD + CHART_DESIGN_HEIGHT;
    const byHeight = usableH > 120 ? usableH / contentH : 1;

    return Math.min(1, Math.max(0.5, Math.min(byWidth, byHeight)));
  }, [canvasZoom, canvasBox]);
  return { scrollRef, canvasZoom, setCanvasZoom, effectiveZoom, stepZoom, ZOOM_MIN, ZOOM_MAX, ZOOM_STEP };
}
