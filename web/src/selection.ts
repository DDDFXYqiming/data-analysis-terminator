import type { Block, ReportPreview, Section } from "./types";

export type Panel = "picker" | "inspector" | "inspector-empty" | "chat";
interface State {
  section: string;
  selections: Map<string, number>;
  panel: Panel;
  floatingChatOpen: boolean;
}

type Action =
  | { type: "profile"; first: string }
  | { type: "section"; id: string }
  | { type: "overview"; id: string }
  | { type: "select"; id: string; index: number; inspect: boolean }
  | { type: "panel"; panel: Exclude<Panel, "chat"> }
  | { type: "chat"; placement: "floating" | "docked" | "closed" }
  | { type: "removeBlock"; id: string; index: number }
  | { type: "closePanel" }
  | { type: "restore"; sections: Section[]; before: Record<string, Block[]>; after: Record<string, Block[]> }
  | { type: "removeSections"; ids: string[]; fallback: string };

export function reduceSelection(state: State, action: Action): State {
  switch (action.type) {
    case "profile":
      return { ...state, panel: state.panel === "picker" ? "inspector-empty" : state.panel, section: action.first, selections: new Map() };
    case "overview": {
      const selections = new Map(state.selections);
      selections.delete(action.id);
      return { ...state, section: action.id, selections, panel: "inspector" };
    }
    case "section":
      return { ...state, section: action.id };
    case "panel":
      return { ...state, panel: action.panel };
    case "chat":
      return {
        ...state,
        floatingChatOpen: action.placement === "floating",
        panel: action.placement === "docked" ? "chat" : state.panel === "chat" ? "inspector-empty" : state.panel,
      };
    case "select":
      return {
        ...state,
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
    case "closePanel":
      return { ...state, panel: "inspector-empty" };
    case "restore": {
      const sections = new Map(action.sections.map(section => [section.id, section.blocks]));
      const selections = new Map<string, number>();
      for (const [id, index] of state.selections) {
        const base = sections.get(id);
        if (!base) continue;
        const selected = (action.before[id] ?? base)[index];
        if (!selected) continue;
        const next = action.after[id] ?? base;
        const key = blockId(selected);
        const position = next.findIndex(block => blockId(block) === key);
        if (position >= 0) selections.set(id, position);
      }
      const section = sections.has(state.section) ? state.section : action.sections[0]?.id ?? "";
      return { ...state, section, selections };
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
