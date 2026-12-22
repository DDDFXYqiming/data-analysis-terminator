import { useLayoutEffect, useRef, useState, type ReactNode } from "react";

// Keep the live panel (including its scroll position) until the split has closed.
// The browser can reverse the same width transition at any point, including mid-drag.
export default function PanelDock({ split, overlay, children }: {
  split: boolean; overlay: boolean; children: ReactNode;
}) {
  const root = useRef<HTMLDivElement>(null);
  const [retained, retain] = useState<ReactNode>(null);
  const closing = !split && !overlay && retained !== null;
  useLayoutEffect(() => {
    if (split) { retain(children); return; }
    if (!closing) { retain(null); return; }
    const movement = root.current?.getAnimations().find(a =>
      a instanceof CSSTransition && a.transitionProperty === "width");
    if (!movement) { retain(null); return; }
    let cancelled = false;
    const release = () => { if (!cancelled) retain(null); };
    void movement.finished.then(release, release);
    return () => { cancelled = true; };
  }, [split, closing, children]);

  return <div className="panel-dock" data-split={split || undefined} data-overlay={overlay || undefined}
    inert={closing}>{closing ? retained : children}</div>;
}
