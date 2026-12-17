import { useEffect, useMemo, useRef, useState } from "react";

export function useCanvas(visible: boolean) {
  const [canvasZoom, setCanvasZoom] = useState<number | "fit">(1);

  const ZOOM_MIN = 0.5;
  const ZOOM_MAX = 2;
  const ZOOM_STEP = 0.1;

  const stepZoom = (current: number, delta: number) =>
    Math.min(ZOOM_MAX, Math.max(ZOOM_MIN, Math.round((current + delta) * 100) / 100));
  const scrollRef = useRef<HTMLDivElement>(null);
  const [canvasBox, setCanvasBox] = useState({ w: 1180, h: 600 });
  useEffect(() => {
    const el = scrollRef.current;
    if (!visible || !el) return;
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

  const PAPER_WIDTH = 1180;
  const CHART_BLOCK_OVERHEAD = 195;
  const CHART_DESIGN_HEIGHT = 420;

  const effectiveZoom = useMemo(() => {
    if (canvasZoom !== "fit") return canvasZoom;

    const usableW = canvasBox.w;
    if (usableW <= 0) return 1;
    const byWidth = usableW / PAPER_WIDTH;

    const usableH = canvasBox.h;
    const contentH = CHART_BLOCK_OVERHEAD + CHART_DESIGN_HEIGHT;
    const byHeight = usableH > 120 ? usableH / contentH : 1;

    return Math.min(1, Math.max(0.5, Math.min(byWidth, byHeight)));
  }, [canvasZoom, canvasBox]);
  return { scrollRef, canvasZoom, setCanvasZoom, effectiveZoom, stepZoom, ZOOM_MIN, ZOOM_MAX, ZOOM_STEP };
}
