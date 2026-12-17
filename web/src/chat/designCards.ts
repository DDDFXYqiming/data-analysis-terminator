const ID = /^[a-f0-9]{32}$/;
const MODULE = /^[a-z][a-z0-9_]{0,119}$/;
const STEP = /^[\w.:-]{1,128}$/;
const str = (s: unknown, limit: number): s is string => typeof s === "string" && s.length > 0 && [...s].length <= limit;
const record = (x: unknown): x is Record<string, unknown> => !!x && typeof x === "object" && !Array.isArray(x);

type CardBase = { v: 1; revision: 1; scope: string; turnId: string; stepId: string; cardId: string; expiresAt: number; title: string; fallback: string };
type Option = { id: string; label: string };
export type ChoiceCard = CardBase & { kind: "choice"; options: Option[] };
export type ModuleCard = CardBase & { kind: "modules"; modules: {name: string; label: string; description: string; params: string[]}[]; matched: number; hasMore: boolean };
export type DesignCard = ChoiceCard | ModuleCard;
export type DesignAnswer = { cardId: string; turnId: string; optionId: string };
export type SelectedDesignAnswer = { answer: DesignAnswer; text: string; scope: string; expiresAt: number };

export function parseDesignCard(input: unknown): DesignCard | null {
  if (!record(input) || input.v !== 1 || input.revision !== 1 ||
      !str(input.scope,32) || !ID.test(input.scope) || !str(input.turnId,32) || !ID.test(input.turnId) ||
      !str(input.cardId,32) || !ID.test(input.cardId) || !str(input.stepId,128) || !STEP.test(input.stepId) ||
      typeof input.expiresAt !== "number" || !Number.isSafeInteger(input.expiresAt) ||
      !str(input.title,160) || !str(input.fallback,220)) return null;
  const base: CardBase = { v: 1, revision: 1, scope: input.scope, turnId: input.turnId, cardId: input.cardId,
    stepId: input.stepId, expiresAt: input.expiresAt, title: input.title, fallback: input.fallback };
  if (input.kind === "choice" && Array.isArray(input.options) && input.options.length >= 2 && input.options.length <= 5) {
    const options: Option[] = [];
    for (const item of input.options) {
      if (!record(item) || !str(item.id,32) || !ID.test(item.id) || !str(item.label,110)) return null;
      options.push({id:item.id,label:item.label});
    }
    if (new Set(options.map(x=>x.id)).size !== options.length) return null;
    return {...base,kind:"choice",options};
  }
  if (input.kind === "modules" && Array.isArray(input.modules) && input.modules.length <= 32 &&
      typeof input.matched === "number" && Number.isSafeInteger(input.matched) &&
      input.matched >= input.modules.length && input.matched <= 9999 && typeof input.hasMore === "boolean") {
    const modules: ModuleCard["modules"] = [];
    for (const item of input.modules) {
      if (!record(item) || !str(item.name,120) || !MODULE.test(item.name) || !str(item.label,100) ||
          (item.description !== "" && !str(item.description,240)) || !Array.isArray(item.params) ||
          item.params.length > 12 || !item.params.every(x=>str(x,64))) return null;
      modules.push({name:item.name,label:item.label,description:item.description as string,params:item.params});
    }
    return {...base,kind:"modules",modules,matched:input.matched,hasMore:input.hasMore};
  }
  return null;
}

export function addDesignCard(cards: DesignCard[], card: DesignCard, scope: unknown, turn: string): DesignCard[] {
  if (card.turnId !== turn || card.scope !== scope || cards.length >= 3 ||
      cards.some(old => old.cardId === card.cardId || old.stepId === card.stepId)) return cards;
  return [...cards, card];
}

export function selectAnswer(card: ChoiceCard, option: Option): SelectedDesignAnswer {
  return { answer:{cardId:card.cardId,turnId:card.turnId,optionId:option.id},
    text:`${card.title}：${option.label}`, scope:card.scope, expiresAt:card.expiresAt };
}
