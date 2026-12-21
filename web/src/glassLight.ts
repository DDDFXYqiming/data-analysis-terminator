// Menus grow upwards. Use the fixed bottom edge as the origin so expanding
// the presets never moves the highlight away from a stationary pointer.
const surfaces = ".zoom-dock, .right-panel[data-free], .reading-tools, .ant-select-dropdown, .ant-popover-container, ul.ant-dropdown-menu";

export function installGlassLight() {
  const allowed = matchMedia("(hover: hover) and (pointer: fine) and (prefers-reduced-motion: no-preference) and (forced-colors: none)");
  let frame = 0;
  let latest: PointerEvent;
  const paint = () => {
    frame = 0;
    const panel = latest.target instanceof Element && latest.target.closest<HTMLElement>(surfaces);
    if (!panel || !panel.isConnected) return;
    const box = panel.getBoundingClientRect();
    panel.style.setProperty("--light-x", `${Math.round(latest.clientX - box.left)}px`);
    panel.style.setProperty("--light-bottom", `${Math.round(box.bottom - latest.clientY)}px`);
  };
  const move = (event: PointerEvent) => {
    if (!allowed.matches || event.pointerType !== "mouse" || document.documentElement.dataset.frost !== "on") return;
    latest = event;
    if (!frame) frame = requestAnimationFrame(paint);
  };
  document.addEventListener("pointermove", move, { passive: true });
  return () => {
    document.removeEventListener("pointermove", move);
    cancelAnimationFrame(frame);
  };
}
