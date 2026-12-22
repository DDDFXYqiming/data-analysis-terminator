import { useLayoutEffect, useRef, useState } from "react";
import { createPortal } from "react-dom";
import { Button } from "antd";
import { LeftOutlined } from "@ant-design/icons";
import { steps, type TourStep } from "../stageTour";

// The cutout lives outside the layout. Keep a gap for focus rings and choose the
// nearest side with enough room, even when a module detail moves below its card.
function place(target: HTMLElement, ring: HTMLElement, bubble: HTMLElement) {
  let b = target.getBoundingClientRect();
  const pad = 12, gap = 22, w = bubble.offsetWidth, h = bubble.offsetHeight;
  // A short screen cannot always fit both figures plus the bubble. In that case
  // point at the occupancy figure, keeping its supporting chart visible alongside.
  if (target.dataset.tour === "figures" && Math.max(b.left, innerWidth - b.right) < w + gap + pad + 6 &&
      Math.max(b.top, innerHeight - b.bottom) < h + gap + pad + 5 && target.lastElementChild) {
    b = target.lastElementChild.getBoundingClientRect();
  }
  const left = Math.max(4, b.left - 6), top = Math.max(4, b.top - 5);
  const right = Math.min(innerWidth - 4, b.right + 6), bottom = Math.min(innerHeight - 4, b.bottom + 5);
  const clamp = (v: number, limit: number) => Math.max(pad, Math.min(v, limit - pad));
  const cx = (left + right) / 2, cy = (top + bottom) / 2;
  let x = clamp(cx - w / 2, innerWidth - w), y = clamp(cy - h / 2, innerHeight - h);
  let side: string;
  if (left > w + gap + pad) { side = "left"; x = left - w - gap; }
  else if (innerWidth - right > w + gap + pad) { side = "right"; x = right + gap; }
  else if (innerHeight - bottom >= h + gap + pad || innerHeight - bottom >= top) {
    side = "bottom"; y = clamp(bottom + gap, innerHeight - h);
  } else { side = "top"; y = clamp(top - gap - h, innerHeight - h); }
  Object.assign(ring.style, { left: `${left}px`, top: `${top}px`, width: `${right - left}px`, height: `${bottom - top}px` });
  Object.assign(bubble.style, { left: `${x}px`, top: `${y}px` });
  bubble.style.setProperty("--arrow-x", `${clamp(cx - x, w)}px`);
  bubble.style.setProperty("--arrow-y", `${clamp(cy - y, h)}px`);
  bubble.dataset.side = side;
}

export default function StorySpotlight({ id, go, exit }: {
  id: TourStep; go: (id: TourStep) => void; exit: () => void;
}) {
  const index = steps.findIndex(s => s.id === id);
  const step = steps[index];
  const ring = useRef<HTMLDivElement>(null);
  const bubble = useRef<HTMLElement>(null);
  const [missing, setMissing] = useState(false);
  useLayoutEffect(() => {
    const tip = bubble.current!, light = ring.current!;
    let target: HTMLElement | null = null;
    let previousDescription: string | null = null;
    let frame = 0;
    const update = () => {
      if (!target) return;
      place(target, light, tip);
    };
    const layer = tip.parentElement!;
    const resize = new ResizeObserver(update);
    const start = performance.now();
    const locate = () => {
      const scope = step.id === "open" ? document : document.querySelector(".story-workspace");
      const el = scope?.querySelector<HTMLElement>(step.target);
      const moving = el?.closest(".panel-dock")?.getAnimations().some(a => a.playState === "running");
      const sweeping = document.documentElement.dataset.workspaceTransition;
      if (el?.offsetHeight && !moving && !sweeping) {
        layer.removeAttribute("data-waiting");
        target = el;
        el.scrollIntoView({ block: "nearest", inline: "nearest", behavior: "instant" });
        resize.observe(el);
        const region = el.closest(".app-body, .report-grid");
        if (region) resize.observe(region);
        resize.observe(tip);
        update();
        previousDescription = el.getAttribute("aria-describedby");
        el.setAttribute("aria-describedby", "story-instruction");
        const focus = el.matches("button,[role=button]") ? el : el.querySelector<HTMLElement>("button:not(:disabled)");
        (focus ?? tip.querySelector<HTMLElement>(".story-continue") ?? tip).focus({ preventScroll: true });
      } else if (performance.now() - start < 3000) {
        layer.setAttribute("data-waiting", "");
        frame = requestAnimationFrame(locate);
      } else {
        layer.removeAttribute("data-waiting");
        setMissing(true);
      }
    };
    setMissing(false);
    locate();
    const allowed = (node: EventTarget | null) => node instanceof Node && (tip.contains(node) || target?.contains(node));
    const guard = (e: Event) => {
      if (!allowed(e.target)) { e.preventDefault(); e.stopImmediatePropagation(); }
    };
    const key = (e: KeyboardEvent) => {
      if (e.key === "Escape") { e.preventDefault(); e.stopImmediatePropagation(); exit(); return; }
      if (e.key === "Tab") {
        const controls = [target?.matches("button,[role=button]") ? target : target?.querySelector("button:enabled"), ...tip.querySelectorAll("button:enabled")]
          .filter((el): el is HTMLElement => el instanceof HTMLElement);
        const at = controls.findIndex(el => el === document.activeElement);
        e.preventDefault();
        controls[(at + (e.shiftKey ? -1 : 1) + controls.length) % controls.length]?.focus({ preventScroll: true });
      } else if ((!allowed(e.target) && !e.ctrlKey && !e.metaKey) ||
        ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "s")) {
        e.preventDefault();
        e.stopImmediatePropagation();
      }
    };
    const events = new AbortController();
    const options = { signal: events.signal, capture: true };
    for (const type of ["pointerdown", "click", "dblclick", "contextmenu"]) window.addEventListener(type, guard, options);
    const keepVisible = (e: WheelEvent | TouchEvent) => {
      if (e.ctrlKey || ("touches" in e && e.touches.length > 1)) return;
      if (!(e.target instanceof Node && tip.contains(e.target))) e.preventDefault();
    };
    window.addEventListener("wheel", keepVisible, { ...options, passive: false });
    window.addEventListener("touchmove", keepVisible, { ...options, passive: false });
    window.addEventListener("keydown", key, options);
    window.addEventListener("resize", update, options);
    window.addEventListener("scroll", update, options);
    return () => {
      events.abort();
      if (previousDescription) target?.setAttribute("aria-describedby", previousDescription);
      else target?.removeAttribute("aria-describedby");
      resize.disconnect();
      cancelAnimationFrame(frame);
    };
  }, [step, exit]);

  return createPortal(<div className="story-layer" data-missing={missing || undefined}>
    <div className="story-light" ref={ring} aria-hidden="true" />
    <aside className="story-bubble" role="dialog" aria-labelledby="story-tip-title" ref={bubble} tabIndex={-1}>
      <header><span>白鹭剧院　{step.part} / 6</span><button type="button" onClick={exit} title="退出引导（Esc）">退出引导</button></header>
      <div key={step.id} className="story-copy" aria-live="polite">
        <h2 id="story-tip-title">{missing ? "找不到这一步的操作" : step.title}</h2>
        <p id="story-instruction">{missing ? "请返回上一步重试，或从首页设置重新开始。" : step.text}</p>
      </div>
      <footer>
        {index > 0 && <Button size="small" type="text" icon={<LeftOutlined />} onClick={() => go(steps[index - 1].id)}>上一步</Button>}
        {"next" in step && !missing && <Button className="story-continue" type="primary" size="small" onClick={() => go(steps[index + 1].id)}>{step.next}</Button>}
      </footer>
    </aside>
  </div>, document.body);
}
