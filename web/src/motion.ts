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
  const running = node?.getAnimations().find(animation => animation.id === "dat-local");
  const opacity = running && node ? getComputedStyle(node).opacity : .46;
  animate(node, [{ opacity }, { opacity: 1 }]);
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
    const prior = old.querySelector<HTMLElement>(".selection-surface");
    const moving = prior?.getAnimations().find(animation => animation.id === "dat-local");
    const a = (moving && prior ? prior : old).getBoundingClientRect();
    const b = next.getBoundingClientRect();
    moving?.cancel();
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
  const previous = useRef<HTMLElement | null>(null);
  useLayoutEffect(() => {
    const scroller = scrollerRef.current;
    const layer = surface.current;
    if (!scroller || !layer) return;
    const next = scroller.querySelector<HTMLElement>(selector);
    const rect = next && !next.closest("[inert]") ? next.getBoundingClientRect() : null;
    const old = previous.current;
    previous.current = rect && rect.width && rect.height ? next : null;
    const running = () => layer.getAnimations().find(a => a.id === "dat-selection-surface");
    const active = running();
    // Measure the composited surface before stopping the previous animation so
    // a fast reverse starts at the painted position, not at the previous goal.
    const fromRect = active ? layer.getBoundingClientRect() : old?.getBoundingClientRect();
    const fromOpacity = active ? getComputedStyle(layer).opacity : "1";
    active?.cancel();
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
    const geometry = (r: DOMRect, origin: DOMRect) => ({ ...local(r, origin), w: r.width, h: r.height });
    const transform = (p: { x: number; y: number }) => `translate(${p.x}px, ${p.y}px)`;
    const apply = (p: ReturnType<typeof geometry>) => Object.assign(layer.style, {
      width: `${p.w}px`, height: `${p.h}px`, transform: transform(p),
    });
    let destination = geometry(rect, box);
    apply(destination);
    layer.style.opacity = "1";
    if (old && old !== next) {
      const visible = (r: DOMRect) => r.width > 0 && r.height > 0 &&
        r.top >= box.top - .5 && r.bottom <= box.bottom + .5;
      if (!old.isConnected || old.closest("[inert]") ||
          !fromRect || !visible(rect) || !visible(fromRect) || scroller.querySelector(".dragging")) {
        animate(layer, [{ opacity: 0 }, { opacity: 1 }], 180, "dat-selection-surface", true);
      } else {
        const from = local(fromRect);
        animate(layer, [
          {
            opacity: fromOpacity,
            transform: `${transform(from)} scale(${fromRect.width / rect.width}, ${fromRect.height / rect.height})`,
          },
          { opacity: 1, transform: transform(destination) },
        ], panelTime, "dat-selection-surface", true);
      }
    }

    // ResizeObserver delivers an initial callback after starting the slide.
    // CSSOM rounds fractional pixels in the serialized transform; compare the
    // measured geometry instead, and only interrupt on an actual layout change.
    const observer = new ResizeObserver(() => {
      const current = geometry(next.getBoundingClientRect(), scroller.getBoundingClientRect());
      if (current.x === destination.x && current.y === destination.y &&
          current.w === destination.w && current.h === destination.h) return;
      running()?.cancel();
      destination = current;
      apply(current);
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
