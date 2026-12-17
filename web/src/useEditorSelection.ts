import { useReducer } from "react";
import { reduceSelection } from "./selection";

export function useEditorSelection(manual: boolean) {
  const [state, dispatch] = useReducer(reduceSelection, {
    section: "", selections: new Map<string, number>(), panel: "inspector-empty", floatingChatOpen: false,
  });
  const idx = state.selections.get(state.section);
  return {
    activeSection: state.section,
    selected: idx === undefined ? null : { sectionId: state.section, idx },
    rightPane: state.panel,
    floatingChatOpen: state.floatingChatOpen,
    dispatch,
    selectBlock: (id: string, index: number) => dispatch({ type: "select", id, index, inspect: manual }),
    closePanel: () => dispatch({ type: "closePanel" }),
    onRightTabChange: (key: string) =>
      dispatch({ type: "panel", panel: key === "picker" ? "picker" : "inspector" }),
  };
}
