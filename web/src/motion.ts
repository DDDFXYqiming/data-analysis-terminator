import { useLayoutEffect, useRef, type RefObject } from "react";

export const ease = "cubic-bezier(.4, 0, .2, 1)";
export const panelTime = 250;
export const reducedMotion = () => window.matchMedia("(prefers-reduced-motion: reduce)").matches;

export function animate(node: Element | null, frames: Keyframe[], duration = panelTime, id = "dat-local", localFeedback = false) {
  if (!node || !node.animate || reducedMotion() ||
      (!localFeedback && document.documentElement.hasAttribute("data-template-transition"))) return;
  node.getAnimations().find(a => a.id === id)?.cancel();
  return node.animate(frames, { id, duration, easing: ease });
}

export function reveal(node: Element | null) {
  animate(node, [{ opacity: .46 }, { opacity: 1 }]);
}

export function useMovingSelection<T extends HTMLElement>(
  root: RefObject<T | null>, selector: string, value: string,
) {
  const previous = useRef<HTMLElement | null>(null);
  useLayoutEffect(() => {
    const next = root.current?.querySelector<HTMLElement>(selector) ?? null;
    const old = previous.current;
    previous.current = next;
    if (!old?.isConnected || !next || next === old || reducedMotion()) return;
    const highlight = next.querySelector<HTMLElement>(".selection-surface");
    const a = old.getBoundingClientRect();
    const b = next.getBoundingClientRect();
    if (!a.width || !b.width || old.closest("[inert]") || Math.abs(a.y - b.y) > b.height * 2.5) {
      reveal(highlight);
      return;
    }
    animate(highlight, [
      { transform: `translate(${a.x - b.x}px, ${a.y - b.y}px) scaleX(${a.width / b.width})` },
      { transform: "none" },
    ], panelTime, "dat-local", true);
  }, [root, selector, value]);
}

export function useSlidingSelection<T extends HTMLElement, S extends HTMLElement>(
  scrollerRef: RefObject<T | null>, selector: string, value: string,
  surface: RefObject<S | null>, layoutKey: string,
) {
  const previous = useRef<{ node: HTMLElement; rect: DOMRect } | null>(null);
  useLayoutEffect(() => {
    // The owner supplies the actual scroll container, not an ancestor to query.
    const scroller = scrollerRef.current;
    const layer = surface.current;
    const next = scroller?.querySelector<HTMLElement>(selector);
    if (!scroller || !layer) return;
    const rect = next && !next.closest("[inert]") ? next.getBoundingClientRect() : null;
    const old = previous.current;
    previous.current = next && rect ? { node: next, rect } : null;
    const stop = () => layer.getAnimations().find(animation => animation.id === "dat-selection-surface")?.cancel();
    stop();
    if (!next || !rect || !rect.width || !rect.height) {
      layer.style.opacity = "0";
      return;
    }
    const box = scroller.getBoundingClientRect();
    const scrollerStyle = getComputedStyle(scroller);
    const paddingLeft = parseFloat(scrollerStyle.paddingLeft) || 0;
    const paddingTop = parseFloat(scrollerStyle.paddingTop) || 0;
    const local = (r: DOMRect, origin = box) => ({
      x: r.left - origin.left - paddingLeft + scroller.scrollLeft,
      y: r.top - origin.top - paddingTop + scroller.scrollTop,
    });
    const place = (r: DOMRect, origin = box) => {
      const to = local(r, origin);
      const width = `${r.width}px`;
      const height = `${r.height}px`;
      const transform = `translate(${to.x}px, ${to.y}px)`;
      if (layer.style.width === width && layer.style.height === height && layer.style.transform === transform) return;
      stop();
      Object.assign(layer.style, { width, height, transform });
    };
    place(rect);
    layer.style.opacity = "1";
    if (old && old.node !== next && !old.node.closest("[inert]")) {
      const fromRect = old.node.isConnected ? old.node.getBoundingClientRect() : old.rect;
      const visible = (r: DOMRect) => r.width > 0 && r.height > 0 &&
        r.top >= box.top - .5 && r.bottom <= box.bottom + .5;
      if (!visible(rect) || !visible(fromRect)) {
        animate(layer, [{ opacity: 0 }, { opacity: 1 }], 180, "dat-selection-surface", true);
      } else {
        const from = local(fromRect);
        const to = local(rect);
        animate(layer, [
          { transform: `translate(${from.x}px, ${from.y}px) scale(${fromRect.width / rect.width}, ${fromRect.height / rect.height})` },
          { transform: `translate(${to.x}px, ${to.y}px)` },
        ], panelTime, "dat-selection-surface", true);
      }
    }

    // A preceding chapter can animate its height without resizing the active row
    // or the scroll viewport. Follow the row while that layout is changing.
    const observer = new ResizeObserver(() => {
      const current = next.getBoundingClientRect();
      place(current, scroller.getBoundingClientRect());
      previous.current = { node: next, rect: current };
    });
    observer.observe(scroller);
    observer.observe(next);
    for (const child of scroller.children) {
      if (child !== layer) observer.observe(child);
    }
    return () => observer.disconnect();
  }, [scrollerRef, selector, value, surface, layoutKey]);
}

export function useWorkspaceMotion(
  center: RefObject<HTMLDivElement | null>, home: boolean, profile: string,
  page: string, section: string, loading: boolean,
) {
  const last = useRef({ home, profile, page, section });
  const entering = useRef(false);
  useLayoutEffect(() => {
    const before = last.current;
    last.current = { home, profile, page, section };
    if (home) {
      entering.current = false;
      return;
    }
    if (before.home || profile !== before.profile) entering.current = true;
    const root = center.current;
    if (loading || !root) return;
    if (entering.current) {
      entering.current = false;
      reveal(root.closest(".app-body"));
      const title = root.querySelector(".canvas-eyebrow > span:first-child");
      animate(title, [{ opacity: .25, translate: "0 5px" }, { opacity: 1, translate: "0" }]);
    } else if (page !== before.page) {
      reveal(page === "catalog" ? root.closest(".app-body")?.querySelector(".catalog-page") ?? null : root);
    } else if (page === "body" && before.section && section !== before.section) {
      reveal(root.querySelector(".canvas-zoom"));
    }
  }, [center, home, profile, page, section, loading]);
}
