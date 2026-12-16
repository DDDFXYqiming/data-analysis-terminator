import { useReducer } from "react";
import type { Block, ReportPreview } from "./types";

export type Panel = "picker" | "inspector" | "inspector-empty" | "chat";
interface State {
  section: string;
  selections: Map<string, number>;
  panel: Panel;
}

type Action =
  | { type: "profile"; first: string }
  | { type: "section"; id: string }
  | { type: "select"; id: string; index: number; inspect: boolean }
  | { type: "clearSelection" }
  | { type: "panel"; panel: Panel }
  | { type: "removeBlock"; id: string; index: number }
  | { type: "insertBlock"; id: string; index: number }
  | { type: "removeSections"; ids: string[]; fallback: string };

function reduce(state: State, action: Action): State {
  switch (action.type) {
    case "profile":
      return { ...state, panel: state.panel === "picker" ? "inspector-empty" : state.panel, section: action.first, selections: new Map() };
    case "section":
      return { ...state, section: action.id };
    case "panel":
      return { ...state, panel: action.panel };
    case "clearSelection": {
      const selections = new Map(state.selections);
      selections.delete(state.section);
      return { ...state, selections };
    }
    case "select":
      return {
        section: action.id,
        selections: new Map(state.selections).set(action.id, action.index),
        panel: action.inspect && state.panel !== "chat" ? "inspector" : state.panel,
      };
    case "removeBlock": {
      const selections = new Map(state.selections);
      const selected = selections.get(action.id);
      if (selected === action.index) selections.delete(action.id);
      else if (selected !== undefined && selected > action.index) selections.set(action.id, selected - 1);
      return { ...state, selections };
    }
    case "insertBlock": {
      const selections = new Map(state.selections);
      const selected = selections.get(action.id);
      if (selected !== undefined && selected >= action.index) {
        selections.set(action.id, selected + 1);
      }
      return { ...state, selections };
    }
    case "removeSections": {
      const selections = new Map(state.selections);
      for (const id of action.ids) selections.delete(id);
      return {
        ...state, selections,
        section: action.ids.includes(state.section) ? action.fallback : state.section,
      };
    }
  }
}

export function useEditorSelection(manual: boolean) {
  const [state, dispatch] = useReducer(reduce, {
    section: "", selections: new Map<string, number>(), panel: "inspector-empty",
  });
  const idx = state.selections.get(state.section);
  return {
    activeSection: state.section,
    selected: idx === undefined ? null : { sectionId: state.section, idx },
    rightPane: state.panel,
    dispatch,
    selectBlock: (id: string, index: number) => dispatch({ type: "select", id, index, inspect: manual }),
    closePanel: () => dispatch({ type: "panel", panel: "inspector-empty" }),
    onRightTabChange: (key: string) =>
      dispatch({ type: "panel", panel: key === "chat" ? "chat" : key === "picker" ? "picker" : "inspector" }),
  };
}

// 同一指标可重复添加。运行时身份随块移动，既不依赖下标也不写入报告配置。
const ids = new WeakMap<Block, string>();
let nextId = 0;
export function blockId(block: Block) {
  let id = ids.get(block);
  if (!id) {
    id = `block-${++nextId}`;
    ids.set(block, id);
  }
  return id;
}

export function patchBlock(block: Block, patch: Partial<Block>): Block {
  const updated = { ...block, ...patch };
  ids.set(updated, blockId(block));
  return updated;
}

export function keepBlockIds(previous: ReportPreview | null, fresh: ReportPreview) {
  if (!previous || previous.profile !== fresh.profile) return;
  const old = new Map(previous.chapters.flatMap(c => c.sections.map(s => [s.id, s.blocks] as const)));
  for (const chapter of fresh.chapters) {
    for (const section of chapter.sections) {
      const blocks = old.get(section.id);
      if (!blocks || blocks.length !== section.blocks.length) continue;
      section.blocks.forEach((block, i) => {
        const prior = blocks[i];
        if (block.metric === prior.metric && block.type === prior.type &&
            JSON.stringify(block.config) === JSON.stringify(prior.config)) {
          ids.set(block, blockId(prior));
        }
      });
    }
  }
}
