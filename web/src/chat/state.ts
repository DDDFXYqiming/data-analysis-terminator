import type { ChatMessage } from "./types";
import { finalNotices, type ChatNotice } from "./notices.ts";

export type ReplyDetails = Pick<ChatMessage,
  "model" | "thinkingLevel" | "modelFallback" | "requestedModel" | "restarted" | "restoredTurns" | "notices"
>;

export function replyDetails(source: ReplyDetails, progress?: ChatNotice[]): ReplyDetails {
  const { model, thinkingLevel, modelFallback, requestedModel, restarted, restoredTurns, notices } = source;
  return {
    model, thinkingLevel, modelFallback, requestedModel, restarted,
    ...(restoredTurns ? { restoredTurns } : {}), notices: notices ?? finalNotices(progress),
  };
}

export type ChatStep = NonNullable<ChatMessage["steps"]>[number];

interface Chat {
  conversation: string;
  messages: ChatMessage[];
  busy: boolean;
  steps: ChatStep[];
}

type Action =
  | { type: "reset"; conversation: string }
  | { type: "send"; message: ChatMessage }
  | { type: "reply"; conversation: string; message: ChatMessage }
  | { type: "step"; conversation: string; step: ChatStep }
  | { type: "receipt"; conversation: string; stepId: string; operationId: string }
  | { type: "finish"; conversation: string; stopped: boolean }
  | { type: "hydrate"; conversation: string; messages: ChatMessage[] }
  | { type: "trialReceipt"; conversation: string; id: string; receipt: NonNullable<ChatMessage["trialReceipt"]> };

export const emptyChat = (conversation: string): Chat => ({
  conversation, messages: [], busy: false, steps: [],
});

export function reduceChat(state: Chat, action: Action): Chat {
  switch (action.type) {
    case "reset": return emptyChat(action.conversation);
    case "hydrate": {
      if (action.conversation !== state.conversation) return state;
      if (state.messages.length) return state;
      return { ...state, messages: action.messages };
    }
    case "trialReceipt":
      if (action.conversation !== state.conversation) return state;
      return { ...state, messages: state.messages.map((m) =>
        m.id === action.id && m.role === "user" ? { ...m, trialReceipt: action.receipt } : m) };
    case "send":
      return { ...state, messages: [...state.messages, action.message], busy: true, steps: [] };
    case "step": {
      if (action.conversation !== state.conversation) return state;
      const steps = state.steps.slice();
      const at = steps.findIndex((s) => s.stepId === action.step.stepId);
      if (at >= 0 && steps[at].state !== "running") return state;
      if (at < 0) steps.push(action.step);
      else steps[at] = { ...steps[at], ...action.step };
      return { ...state, steps };
    }
    case "receipt":
      if (state.conversation !== action.conversation) return state;
      return { ...state, steps: state.steps.map((step) => step.stepId === action.stepId
        ? { ...step, operationId: action.operationId } : step) };
    case "finish": {
      if (state.conversation !== action.conversation) return state;
      const messages = state.messages.slice();
      const last = messages[messages.length - 1];
      if (last?.role === "assistant" && state.steps.length) {
        messages[messages.length - 1] = {
          ...last,
          steps: state.steps.map(step => step.state === "running"
            ? { ...step, state: action.stopped ? "stopped" : "failed" } : step),
        };
      }
      return { ...state, messages, busy: false, steps: [] };
    }
    case "reply": {
      if (action.conversation !== state.conversation) return state;
      const messages = state.messages.slice();
      const index = messages.findIndex((m) => m.id === action.message.id);
      messages[index < 0 ? messages.length : index] = action.message;
      return { ...state, messages };
    }
  }
}
