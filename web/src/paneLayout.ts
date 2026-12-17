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

export function fitZoom(width: number, height: number) {
  if (width <= 0) return 1;
  const paperWidth = 1180;
  const chartWithHeader = 420 + 195;
  const byHeight = height > 120 ? height / chartWithHeader : 1;
  return Math.min(1, Math.max(0.5, Math.min(width / paperWidth, byHeight)));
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
  const right = view !== "editor" ? "hidden"
    : !manual && rightPane !== "chat" ? "inspector-empty"
    : rightPane === "picker" && (!hasSection || !bodyView) ? "inspector-empty"
    : rightPane;
  return {
    bodyView, right,
    expanded: right !== "hidden" && right !== "inspector-empty",
    chatOpen: right === "chat" || (view === "editor" && floatingChatOpen),
  };
}
