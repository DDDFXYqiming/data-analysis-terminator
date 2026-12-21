// Menus grow upwards. Use the fixed bottom edge as the origin so expanding
// the presets never moves the highlight away from a stationary pointer.
const surfaces = ".zoom-dock, .right-panel[data-free], .reading-tools, .ant-select-dropdown, .ant-popover-container, ul.ant-dropdown-menu";

export function installGlassLight() {
  const allowed = matchMedia("(hover: hover) and (pointer: fine) and (prefers-reduced-motion: no-preference) and (forced-colors: none)");
  let frame = 0;
  let active: HTMLElement | null = null;
  let latest: PointerEvent;

  const reset = () => {
    if (frame) cancelAnimationFrame(frame);
    frame = 0;
    if (!active) return;
    active.removeEventListener("pointerleave", reset);
    active.style.removeProperty("--light-x");
    active.style.removeProperty("--light-bottom");
    active.style.removeProperty("--light-reach");
    active = null;
  };
  const paint = () => {
    frame = 0;
    if (!active?.isConnected) return reset();
    const box = active.getBoundingClientRect();
    const x = Math.round(latest.clientX - box.left);
    const bottom = Math.round(box.bottom - latest.clientY);
    if (x < 0 || x > box.width || bottom < 0 || bottom > box.height) return reset();
    active.style.setProperty("--light-x", `${x}px`);
    active.style.setProperty("--light-bottom", `${bottom}px`);
    if (active.classList.contains("zoom-dock")) {
      // Narrow the reflection around the curved ends, preserving the twin
      // highlights along the straight section of the zoom control.
      const edge = Math.min(x, box.width - x);
      active.style.setProperty("--light-reach", `${Math.min(180, 32 + 3 * edge)}px`);
    }
  };
  const move = (event: PointerEvent) => {
    if (!allowed.matches || event.pointerType !== "mouse" || document.documentElement.dataset.frost !== "on") return reset();
    const panel = event.target instanceof Element ? event.target.closest<HTMLElement>(surfaces) : null;
    if (panel !== active) {
      reset();
      active = panel;
      active?.addEventListener("pointerleave", reset);
    }
    if (!active) return;
    latest = event;
    if (!frame) frame = requestAnimationFrame(paint);
  };
  document.addEventListener("pointermove", move, { passive: true });
  document.addEventListener("pointercancel", reset);
  window.addEventListener("blur", reset);
  allowed.addEventListener("change", reset);
  return () => {
    reset();
    document.removeEventListener("pointermove", move);
    document.removeEventListener("pointercancel", reset);
    window.removeEventListener("blur", reset);
    allowed.removeEventListener("change", reset);
  };
}
