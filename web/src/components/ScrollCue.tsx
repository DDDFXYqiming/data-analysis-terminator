import { useLayoutEffect, useRef, type RefObject } from "react";
import "./ScrollCue.css";

type Props = {
  target: RefObject<HTMLElement | null>;
  fade?: boolean;
  thumb?: boolean;
  current?: string;
};

const edge = 28;

function revealFocus(root: HTMLElement, item: HTMLElement) {
  if (item === root || item.closest("[inert]") || !root.clientHeight) return;
  const box = root.getBoundingClientRect();
  const rect = item.getBoundingClientRect();
  if (!rect.height || rect.height + 2 * edge > box.height) return;
  if (rect.top < box.top + edge) root.scrollTop -= box.top + edge - rect.top;
  else if (rect.bottom > box.bottom - edge) root.scrollTop += rect.bottom - box.bottom + edge;
}

export function ScrollCue({ target, fade = true, thumb = true, current }: Props) {
  const thumbRef = useRef<HTMLDivElement>(null);
  useLayoutEffect(() => {
    const root = target.current;
    const bar = thumbRef.current;
    if (!root) return;
    root.dataset.scrollCue = fade ? "fade" : "plain";
    let frame = 0;
    let timer = 0;
    let drag: { id: number; y: number; top: number } | undefined;
    let ratio = 0;
    let hovering = false;
    const hideLater = () => {
      clearTimeout(timer);
      if (bar && !drag && !hovering) timer = window.setTimeout(() => delete bar.dataset.visible, 1000);
    };
    const wake = () => {
      if (!bar) return;
      if (!bar.hidden) bar.dataset.visible = "";
      hideLater();
    };
    const nativeTab = root.getAttribute("tabindex");
    const update = () => {
      frame = 0;
      const height = root.clientHeight;
      const content = root.scrollHeight;
      const extent = content - height;
      const offset = Math.max(0, Math.min(extent, root.scrollTop));
      const overflow = extent > 1 && height > 0;
      if (nativeTab === null && root.tabIndex !== (overflow ? 0 : -1)) root.tabIndex = overflow ? 0 : -1;
      if (fade) {
        const depth = Math.min(edge, height / 3);
        const alpha = (distance: number) => !overflow || distance <= 1 ? 1 :
          Math.max(0, 1 - (distance - 1) / Math.max(1, depth));
        root.style.setProperty("--fade-start", String(alpha(offset)));
        root.style.setProperty("--fade-end", String(alpha(extent - offset)));
        root.toggleAttribute("data-overflow", overflow);
      }
      if (!bar) return;
      const track = Math.max(0, height - 8);
      const length = Math.min(track, Math.max(32, track * height / Math.max(1, content)));
      ratio = overflow ? (track - length) / extent : 0;
      const x = ratio ? root.offsetLeft + root.clientWidth - 15 : 0;
      const y = ratio ? root.offsetTop + 4 + ratio * offset : 0;
      if (bar.hidden !== !ratio) bar.hidden = !ratio;
      if (ratio) {
        bar.style.height = length + "px";
        bar.style.transform = "translate(" + x + "px," + y + "px)";
      } else {
        delete bar.dataset.visible;
        hovering = false;
      }
    };
    const schedule = () => {
      if (!frame) frame = requestAnimationFrame(update);
    };
    const scroll = () => { schedule(); wake(); };
    const approach = (e: PointerEvent) => {
      if (e.pointerType === "touch" || e.buttons || !ratio) return;
      const distance = root.getBoundingClientRect().right - e.clientX;
      if (distance >= 0 && distance < 20) wake();
    };
    const enter = () => { hovering = true; wake(); };
    const leave = () => { hovering = false; hideLater(); };
    const down = (e: PointerEvent) => {
      if (!bar || !ratio || e.button !== 0 || drag) return;
      e.preventDefault();
      e.stopPropagation();
      drag = { id: e.pointerId, y: e.clientY, top: root.scrollTop };
      bar.setPointerCapture(e.pointerId);
      bar.dataset.dragging = "";
      wake();
    };
    const move = (e: PointerEvent) => {
      if (drag && e.pointerId === drag.id && ratio) root.scrollTop = drag.top + (e.clientY - drag.y) / ratio;
    };
    const finish = (e: PointerEvent) => {
      if (!bar || drag?.id !== e.pointerId) return;
      drag = undefined;
      delete bar.dataset.dragging;
      leave();
    };
    const wheel = (e: WheelEvent) => {
      if (e.ctrlKey || !e.deltaY) return;
      e.preventDefault();
      root.scrollTop += e.deltaY * (e.deltaMode === 1 ? 16 : e.deltaMode === 2 ? root.clientHeight : 1);
    };
    const focus = (e: FocusEvent) => {
      if (fade && e.target instanceof HTMLElement && e.target.matches(":focus-visible")) revealFocus(root, e.target);
    };
    const controller = new AbortController();
    const { signal } = controller;
    root.addEventListener("scroll", scroll, { passive: true, signal });
    root.addEventListener("focusin", focus, { signal });
    if (bar) {
      root.addEventListener("pointermove", approach, { passive: true, signal });
      bar.addEventListener("pointerenter", enter, { signal });
      bar.addEventListener("pointerleave", leave, { signal });
      bar.addEventListener("pointerdown", down, { signal });
      bar.addEventListener("pointermove", move, { signal });
      bar.addEventListener("lostpointercapture", finish, { signal });
      bar.addEventListener("wheel", wheel, { passive: false, signal });
    }
    const resize = new ResizeObserver(schedule);
    resize.observe(root);
    if (root.parentElement) resize.observe(root.parentElement);
    for (const child of root.children) resize.observe(child);
    const mutations = new MutationObserver(records => {
      for (const record of records) {
        for (const child of record.removedNodes) if (child instanceof Element) resize.unobserve(child);
        for (const child of record.addedNodes) if (child instanceof Element) resize.observe(child);
      }
      schedule();
    });
    mutations.observe(root, { childList: true });
    update();
    return () => {
      mutations.disconnect();
      resize.disconnect();
      controller.abort();
      cancelAnimationFrame(frame);
      clearTimeout(timer);
      if (nativeTab === null) root.removeAttribute("tabindex");
      delete root.dataset.scrollCue;
      root.removeAttribute("data-overflow");
      root.style.removeProperty("--fade-start");
      root.style.removeProperty("--fade-end");
    };
  }, [target, fade, thumb]);

  useLayoutEffect(() => {
    const root = target.current;
    const item = current && root?.querySelector<HTMLElement>(".outline-section.active");
    if (!root || !item) return;
    revealFocus(root, item);
    const observer = new ResizeObserver(() => revealFocus(root, item));
    observer.observe(root);
    return () => observer.disconnect();
  }, [target, current]);

  return thumb ? <div ref={thumbRef} className="scroll-cue" aria-hidden="true" hidden /> : null;
}
