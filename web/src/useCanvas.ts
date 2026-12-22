import { useEffect, useRef, useState } from "react";
import { canvasGeometry, FLOW_WIDTH } from "./paneLayout";

export function useCanvas(visible: boolean, immersive: boolean) {
  const [canvasZoom, setCanvasZoom] = useState<number | "fit">("fit");
  const scrollRef = useRef<HTMLDivElement>(null);
  const [contentWidth, setContentWidth] = useState(0);
  const fluid = canvasZoom === "fit" && !immersive;
  useEffect(() => {
    const el = scrollRef.current;
    if (!visible || !el) return;
    // During a dock animation the CSS width is fluid. Don't re-render App for each pixel.
    const ro = new ResizeObserver(([entry]) => {
      const width = entry.contentRect.width;
      if (width > 0) setContentWidth(fluid ? Math.min(width, FLOW_WIDTH) : width);
    });
    ro.observe(el);
    return () => ro.disconnect();
  }, [visible, fluid]);

  const geometry = canvasGeometry(contentWidth, canvasZoom, immersive);
  return { scrollRef, canvasZoom, setCanvasZoom, ...geometry };
}
