import type { Panel } from "./selection";

export const MIN_WIDTH = 300;
const COLLAPSED_WIDTH = 44;
const CENTER_RESERVE = 598;
const SPLITTER_WIDTH = 8;

export function paneGeometry(viewportWidth: number, preference: number, expanded: boolean) {
  const outlineWidth = Math.round(Math.max(248, Math.min(268, viewportWidth * 0.2)));
  const byPercent = viewportWidth * 0.45;
  const byReserve = viewportWidth - outlineWidth - SPLITTER_WIDTH - CENTER_RESERVE;
  const maxWidth = Math.min(byPercent, byReserve);
  const canSideBySide = maxWidth >= MIN_WIDTH;
  const overlayMax = Math.max(MIN_WIDTH, Math.round(viewportWidth - outlineWidth - 24));
  const overlayWidth = Math.min(Math.max(preference, MIN_WIDTH), overlayMax);
  const openWidth = canSideBySide ? Math.min(overlayWidth, maxWidth) : overlayWidth;
  const width = expanded ? openWidth : COLLAPSED_WIDTH;
  return {
    outlineWidth, width, openWidth, maxWidth, canSideBySide, overlay: !canSideBySide && expanded,
    dockFits: viewportWidth - outlineWidth - (expanded ? overlayWidth : COLLAPSED_WIDTH) - 32 >= 160,
  };
}

export const ZOOM_MIN = 0.5;
export const ZOOM_MAX = 2;
const PAPER_WIDTH = 1180;

// A side-by-side pane leaves at least 598px before canvas padding. Reflow the
// report at native type size there; preserve fixed paper for print view and manual zoom.
export const FLOW_WIDTH = 520;
export function canvasGeometry(contentWidth: number, zoom: number | "fit", immersive: boolean) {
  if (zoom === "fit" && !immersive && contentWidth >= FLOW_WIDTH) {
    return { paperWidth: contentWidth, effectiveZoom: 1, scrollX: false };
  }
  const paperWidth = immersive ? PAPER_WIDTH : Math.max(PAPER_WIDTH, contentWidth);
  const fit = contentWidth > 0 ? Math.min(1, contentWidth / paperWidth) : 1;
  const effectiveZoom = zoom === "fit" ? Math.max(ZOOM_MIN, fit) : zoom;
  return { paperWidth, effectiveZoom, scrollX: contentWidth > 0 && paperWidth * effectiveZoom > contentWidth + 1 };
}

type PaneContext = {
  view: "editor" | "catalog";
  editorTab: "body" | "ledgers" | "fields";
  rightPane: Panel;
  floatingChatOpen: boolean;
  manual: boolean;
  hasSection: boolean;
};

export function paneLayout({ view, editorTab, rightPane, floatingChatOpen, manual, hasSection }: PaneContext) {
  const bodyView = view === "editor" && editorTab === "body";
  const right = view === "catalog" ? (rightPane === "chat" ? "chat" : "hidden")
    : !manual && rightPane !== "chat" ? "inspector-empty"
    : rightPane === "picker" && (!hasSection || !bodyView) ? "inspector-empty"
    : rightPane;
  return {
    bodyView, right,
    expanded: right !== "hidden" && right !== "inspector-empty",
    chatOpen: right === "chat" || floatingChatOpen,
  };
}
