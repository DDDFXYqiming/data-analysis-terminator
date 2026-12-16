import { useReducer } from "react";
import { reduceSelection } from "./selection";

export function useEditorSelection(manual: boolean) {
  const [state, dispatch] = useReducer(reduceSelection, {
    section: "", selections: new Map<string, number>(), panel: "inspector-empty",
  });
  const idx = state.selections.get(state.section);
  return {
    activeSection: state.section,
    selected: idx === undefined ? null : { sectionId: state.section, idx },
    rightPane: state.panel,
    dispatch,
    selectBlock: (id: string, index: number) => dispatch({ type: "select", id, index, inspect: manual }),
    closePanel: () => dispatch({ type: "closePanel" }),
    onRightTabChange: (key: string) =>
      dispatch({ type: "panel", panel: key === "chat" ? "chat" : key === "picker" ? "picker" : "inspector" }),
  };
}
