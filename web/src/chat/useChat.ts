import { useEffect, useReducer, useRef } from "react";
import { flushSync } from "react-dom";
import { chatWithAIStream, fetchChatHistory } from "../api";
import type { DraftOp } from "../api";
import type { ChatMessage } from "./types";

export type ChatStep = NonNullable<ChatMessage["steps"]>[number];

interface Chat {
  conversation: string;
  messages: ChatMessage[];
  busy: boolean;
  /** 当前这一轮的工具步骤；新一轮开始时清空 */
  steps: ChatStep[];
}

type Action =
  | { type: "reset"; conversation: string }
  | { type: "send"; message: ChatMessage }
  | { type: "reply"; conversation: string; message: ChatMessage }
  | { type: "step"; conversation: string; step: ChatStep }
  | { type: "receipt"; conversation: string; stepId: string; operationId: string }
  | { type: "finish"; conversation: string; stopped: boolean }
  /** 刷新后从服务端落盘记录恢复（issue #536）；只在当前还空着时水合。 */
  | { type: "hydrate"; conversation: string; messages: ChatMessage[] };

function lastAssistantIndex(messages: ChatMessage[]): number {
  for (let i = messages.length - 1; i >= 0; i -= 1) {
    if (messages[i].role === "assistant") return i;
  }
  return -1;
}

const newConversation = () => `c-${Date.now()}-${Math.random().toString(36).slice(2, 8)}`;
/* 刷新页面即失忆（issue #536）：会话 ID 和消息都只活在内存里。
 * ID 落 localStorage（跨刷新认回同一段会话），消息从服务端落盘记录恢复。 */
const CONV_KEY = "terminator.chat.conversation";
const CONV_RE = /^[A-Za-z0-9._-]{1,120}$/;

function saveConversation(id: string) {
  try {
    localStorage.setItem(CONV_KEY, id);
  } catch {
    /* 隐私模式等写不进就退化成单页会话 */
  }
}

function savedConversation(): string {
  try {
    const saved = localStorage.getItem(CONV_KEY);
    if (saved && CONV_RE.test(saved)) return saved;
  } catch {
    /* 同上 */
  }
  const fresh = newConversation();
  saveConversation(fresh);
  return fresh;
}

const emptyChat = (conversation: string): Chat => ({
  conversation, messages: [], busy: false, steps: [],
});

function reduce(state: Chat, action: Action): Chat {
  switch (action.type) {
    case "reset": return emptyChat(action.conversation);
    case "hydrate": {
      if (action.conversation !== state.conversation) return state;
      // 已经有消息（用户先聊上了）就别用旧历史盖掉现场
      if (state.messages.length) return state;
      return { ...state, messages: action.messages };
    }
    case "send": {
      const messages = state.steps.length
        ? state.messages.map((m, i) =>
            i === lastAssistantIndex(state.messages)
              ? { ...m, steps: state.steps.map((s) => ({ ...s })) }
              : m,
          )
        : state.messages;
      return { ...state, messages: [...messages, action.message], busy: true, steps: [] };
    }
    case "step": {
      if (action.conversation !== state.conversation) return state;
      const steps = state.steps.slice();
      const at = steps.findIndex((s) => s.stepId === action.step.stepId);
      if (at < 0) steps.push(action.step);
      else steps[at] = { ...steps[at], ...action.step };
      return { ...state, steps };
    }
    case "receipt":
      if (state.conversation !== action.conversation) return state;
      return { ...state, steps: state.steps.map((step) => step.stepId === action.stepId
        ? { ...step, operationId: action.operationId } : step) };
    case "finish":
      if (state.conversation !== action.conversation) return state;
      return { ...state, busy: false, steps: state.steps.map((step) => step.state === "running"
        ? { ...step, state: action.stopped ? "stopped" : "failed" } : step) };
    case "reply": {
      if (action.conversation !== state.conversation) return state;
      const messages = state.messages.slice();
      const index = messages.findIndex((m) => m.id === action.message.id);
      messages[index < 0 ? messages.length : index] = action.message;
      return { ...state, messages };
    }
  }
}

export function useChat() {
  const [state, dispatch] = useReducer(reduce, undefined, () => emptyChat(savedConversation()));
  const { conversation } = state;
  // 草稿跨面板卸载保留，打字只更新 ChatPanel。
  const draft = useRef("");
  const active = useRef(conversation);
  const inFlight = useRef<string | null>(null);
  const abortRef = useRef<AbortController | null>(null);

  /* 刷新后从服务端落盘记录恢复（issue #536）。只跑一次、只在还空着时水合；
   * 恢复失败当新会话用，不打扰用户。 */
  useEffect(() => {
    let alive = true;
    (async () => {
      try {
        const rows = await fetchChatHistory(conversation);
        if (!alive || !rows.length) return;
        const messages: ChatMessage[] = [];
        rows.forEach((row, i) => {
          const createdAt = row.at ? Date.parse(row.at) || Date.now() : Date.now();
          if (row.role === "user") {
            // 发送时把引用拼成了「【label】\n正文」，这里按同一切法拆回去
            const m = /^【([^】]*)】\n([\s\S]*)$/.exec(row.text || "");
            messages.push({
              id: `t-u-${i}`, role: "user",
              referenceLabel: m ? m[1] : undefined,
              reference: m ? "auto" : undefined,
              content: m ? m[2] : row.text || "",
              createdAt, status: "ok",
            });
          } else {
            messages.push({
              id: `t-a-${i}`, role: "assistant", content: row.content || "",
              createdAt, status: "ok",
              model: row.model, modelFallback: row.modelFallback,
              requestedModel: row.requestedModel, restarted: row.restarted,
            });
          }
        });
        dispatch({ type: "hydrate", conversation, messages });
      } catch {
        /* 历史读不到就当新会话 */
      }
    })();
    return () => {
      alive = false;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps -- 只在挂载恢复一次
  }, []);

  /**
   * `onDraftOp` 由调用方提供（App 层），因为只有它拿得到编辑器的 `renameNode`。
   * useChat 只负责把事件透过去，不关心草稿怎么应用。
   */
  const send = async (
    text: string,
    profile: string,
    context: Record<string, unknown>,
    onDraftOp: (op: DraftOp) => string | undefined | false | { refusal: string },
    referenceLabel: string,
    reference: string,
  ) => {
    if (state.busy || inFlight.current === conversation || active.current !== conversation) return;
    inFlight.current = conversation;
    const controller = new AbortController();
    abortRef.current = controller;
    const now = Date.now();
    dispatch({ type: "send", message: { id: `u-${now}`, role: "user", referenceLabel, reference, content: text, createdAt: now, status: "ok" } });
    let streamed = "";
    const blocked = new Map<string, string>();
    const conflict = reference.startsWith("module:")
      ? "引用的是模块模板，未提交草稿提案。要编辑实例，请改为引用具体指标或内容块。"
      : "提案与引用的内容块不一致，已拦截该操作，请重新选择。";
    const reply = (
      content: string,
      status: ChatMessage["status"],
      /** 这一轮的后端事实：实际模型、降级、会话是否新建（#539 / #537）。 */
      meta?: Pick<ChatMessage, "model" | "modelFallback" | "requestedModel" | "restarted">,
    ) => {
      dispatch({ type: "reply", conversation, message: {
        id: `a-${now}`, role: "assistant", content, createdAt: Date.now(), status, ...meta,
      } });
    };
    const interrupted = (msg: string) => reply(
      streamed ? `${streamed}\n\n（中断：${msg}）` : `请求失败：${msg}`, "error",
    );
    try {
      await chatWithAIStream(
        { conversationId: conversation, text: `【${referenceLabel}】
${text}`, profile: profile || undefined, context },
        {
          onDelta: (delta) => {
            streamed += delta;
            flushSync(() => reply(streamed, "pending"));
          },
          onDraftOp: (op) => {
            if (active.current !== conversation) return;
            const operationId = onDraftOp(op);
            if (operationId === false) {
              blocked.set(op.stepId ?? "", conflict);
              return;
            }
            if (operationId && typeof operationId === "object" && "refusal" in operationId) {
              blocked.set(op.stepId ?? "", operationId.refusal);
              return;
            }
            if (op.stepId && operationId) {
              dispatch({ type: "receipt", conversation, stepId: op.stepId, operationId });
            }
          },
          onToolStep: (step) => {
            if (active.current !== conversation) return;
            const refusal = blocked.get(step.stepId);
            dispatch({ type: "step", conversation, step: refusal !== undefined
              ? { ...step, state: "failed", error: refusal } : step });
          },
          onDone: (final) => reply(blocked.size
            ? Array.from(new Set(blocked.values())).join("；")
            : final.content || streamed || "（模型返回了空内容）", "ok", {
            /*
             * 把后端已经算好的事实带进消息（issue #539 / #537）。
             *
             * 这些字段一直都在流里（`model`、`model_fallback`、
             * `requested_model`、`restarted`），`api.ts` 也解析好了，只是
             * 这里原先只取 `final.content`，其余全丢 —— 回答变差时用户
             * 只能怪「AI 笨」，会话被回收时用户以为模型还记得。
             */
            model: final.model,
            modelFallback: final.modelFallback,
            requestedModel: final.requestedModel,
            restarted: final.restarted,
          }),
          onError: interrupted,
          signal: controller.signal,
          onAborted: () =>
            reply(streamed ? `${streamed}\n\n（已停止，上面是中断前的内容）` : "（已停止）", "stopped"),
        },
      );
    } catch (error) {
      const raw = error instanceof Error ? error.message : String(error);
      interrupted(/"detail"\s*:\s*"([^"]*)"/.exec(raw)?.[1] ?? raw);
    } finally {
      abortRef.current = null;
      if (inFlight.current === conversation) inFlight.current = null;
      dispatch({ type: "finish", conversation, stopped: controller.signal.aborted });
    }
  };

  const cancel = () => {
    abortRef.current?.abort();
  };

  return {
    ...state, send, draft, cancel,
    reset: () => {
      draft.current = "";
      active.current = newConversation();
      saveConversation(active.current);
      dispatch({ type: "reset", conversation: active.current });
    },
  };
}
