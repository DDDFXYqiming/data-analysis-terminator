import type { Panel } from "./useEditorSelection";

type PaneContext = {
  view: "editor" | "catalog";
  editorTab: "body" | "ledgers" | "fields";
  rightPane: Panel;
  manual: boolean;
  hasSection: boolean;
};

export function paneLayout({ view, editorTab, rightPane, manual, hasSection }: PaneContext) {
  const bodyView = view === "editor" && editorTab === "body";
  const right = view !== "editor" ? "hidden"
    : !manual && rightPane !== "chat" ? "inspector-empty"
    : rightPane === "picker" && (!hasSection || !bodyView) ? "inspector-empty"
    : rightPane;
  return { bodyView, right, expanded: right !== "hidden" && right !== "inspector-empty" };
}
