const FOCUS_KEYS = new Set([
  "Tab",
  "ArrowUp",
  "ArrowDown",
  "ArrowLeft",
  "ArrowRight",
  "Home",
  "End",
  "PageUp",
  "PageDown",
  "Enter",
  " ",
]);

export function installFocusModality(doc: Document = document) {
  const root = doc.documentElement;
  const setModality = (value: "pointer" | "keyboard") => {
    if (root.dataset.focusModality !== value) root.dataset.focusModality = value;
  };

  setModality("keyboard");

  const onPointerDown = () => setModality("pointer");
  const onKeyDown = (event: KeyboardEvent) => {
    if (event.ctrlKey || event.metaKey || event.altKey) return;
    if (FOCUS_KEYS.has(event.key)) setModality("keyboard");
  };

  doc.addEventListener("pointerdown", onPointerDown, true);
  doc.addEventListener("keydown", onKeyDown, true);

  return () => {
    doc.removeEventListener("pointerdown", onPointerDown, true);
    doc.removeEventListener("keydown", onKeyDown, true);
    delete root.dataset.focusModality;
  };
}
