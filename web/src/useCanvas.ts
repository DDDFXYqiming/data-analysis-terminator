import { useEffect, useRef, useState } from "react";
import { canvasGeometry } from "./paneLayout";

export function useCanvas(visible: boolean, immersive: boolean) {
  const [canvasZoom, setCanvasZoom] = useState<number | "fit">("fit");
  const scrollRef = useRef<HTMLDivElement>(null);
  const [contentWidth, setContentWidth] = useState(0);
  useEffect(() => {
    const el = scrollRef.current;
    if (!visible || !el) return;
    const ro = new ResizeObserver(([entry]) => setContentWidth(entry.contentRect.width));
    ro.observe(el);
    return () => ro.disconnect();
  }, [visible]);

  const geometry = canvasGeometry(contentWidth, canvasZoom, immersive);
  return { scrollRef, canvasZoom, setCanvasZoom, ...geometry };
}
