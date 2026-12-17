import { useEffect, useRef, useState } from "react";
import { fitZoom } from "./paneLayout";

export function useCanvas(visible: boolean) {
  const [canvasZoom, setCanvasZoom] = useState<number | "fit">(1);

  const ZOOM_MIN = 0.5;
  const ZOOM_MAX = 2;
  const ZOOM_STEP = 0.1;
  const stepZoom = (current: number, delta: number) =>
    Math.min(ZOOM_MAX, Math.max(ZOOM_MIN, Math.round((current + delta) * 100) / 100));
  const scrollRef = useRef<HTMLDivElement>(null);
  const [fit, setFit] = useState(() => fitZoom(1180, 600));
  useEffect(() => {
    const el = scrollRef.current;
    if (!visible || !el) return;
    if (canvasZoom !== "fit") return;
    const measure = () => setFit(fitZoom(el.clientWidth, el.clientHeight));
    const ro = new ResizeObserver(measure);
    ro.observe(el);
    measure();
    return () => ro.disconnect();
  }, [visible, canvasZoom]);

  const effectiveZoom = canvasZoom === "fit" ? fit : canvasZoom;
  return { scrollRef, canvasZoom, setCanvasZoom, effectiveZoom, stepZoom, ZOOM_MIN, ZOOM_MAX, ZOOM_STEP };
}
