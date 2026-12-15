import { useEffect, useLayoutEffect, useReducer, useRef, useState } from "react";
import { flushSync } from "react-dom";
import { changeQueue, chatWithAIStream, fetchChatHistory } from "../api";
import type { DraftOp } from "../api";
import type { ChatMessage } from "./types";
import { conversationFor, rememberTask, recoverTask, unfinishedTask, type Task } from "./task";
import { emptyChat, reduceChat } from "./state";
import { replaceNotice, settleNotices, type ChatNotice } from "./notices";

export function useChat(profile: string, design = false, enabled = true) {
  const scope = design ? `design/${profile}` : profile;
  const historyProfile = design ? "" : profile;
  const [state, dispatch] = useReducer(reduceChat, undefined, () => emptyChat(conversationFor(scope)));
  const { conversation } = state;
  // 草稿跨面板卸载保留，打字只更新 ChatPanel。
  const draft = useRef({ text: "", resuming: false });
  const active = useRef(conversation);
  const control = useRef("");
  const [queue, setQueue] = useState({ steering: [] as string[], followUp: [] as string[] });
  const [delivered, setDelivered] = useState<string[]>([]);
  const [settled, setSettled] = useState(false);
  const [notices, setNotices] = useState<ChatNotice[]>([]);
  const noticesRef = useRef<ChatNotice[]>([]);
  const inFlight = useRef<string | null>(null);
  const abortRef = useRef<AbortController | null>(null);

  const profileRef = useRef(scope);
  useLayoutEffect(() => {
    if (profileRef.current === scope) return;
    profileRef.current = scope;
    abortRef.current?.abort();
    draft.current = { text: "", resuming: false };
    active.current = conversationFor(scope);
    control.current = "";
    setQueue({ steering: [], followUp: [] });
    setDelivered([]);
    setNotices([]);
    noticesRef.current = [];
    dispatch({ type: "reset", conversation: active.current });
  }, [scope]);

  useEffect(() => {
    if (!enabled || conversation !== active.current) return;
    let alive = true;
    const task = unfinishedTask(scope, conversation);
    (async () => {
      const messages: ChatMessage[] = [];
      const rows = await fetchChatHistory(conversation, historyProfile).catch(() => []);
      if (!alive || active.current !== conversation) return;
      if (rows.length) {
        let previousUser: ChatMessage | undefined;
        rows.forEach((row, i) => {
          const createdAt = row.at ? Date.parse(row.at) || Date.now() : Date.now();
          if (row.role === "user") {
            // 发送时把引用拼成了「【label】\n正文」，这里按同一切法拆回去
            const m = row.referenceLabel ? null : /^【([^】]*)】\n([\s\S]*)$/.exec(row.text || "");
            const userMessage: ChatMessage = {
              id: `t-u-${i}`, role: "user",
              referenceLabel: row.referenceLabel ?? m?.[1],
              reference: design ? "plan" : m ? "auto" : undefined,
              content: m ? m[2] : row.text || "",
              createdAt, status: "ok",
            };
            messages.push(userMessage);
            previousUser = userMessage;
          } else {
            if (row.trialReceipt && previousUser) previousUser.trialReceipt = row.trialReceipt;
            messages.push({
              id: `t-a-${i}`, role: "assistant", content: row.content || "",
              createdAt, status: "ok",
              model: row.model, modelFallback: row.modelFallback, thinkingLevel: row.thinkingLevel,
              supplements: row.supplements,
              steps: row.steps?.map(s => ({ stepId: s.id, tool: s.tool, state: s.state })),
              requestedModel: row.requestedModel, restarted: row.restarted,
              notices: row.notices,
            });
          }
        });
      }
      if (task) recoverTask(messages, task);
      if (messages.length) dispatch({ type: "hydrate", conversation, messages });
    })();
    return () => { alive = false; };
  }, [scope, conversation, enabled, historyProfile, design]);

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
    const controlId = Array.from(crypto.getRandomValues(new Uint8Array(16)), n => n.toString(16).padStart(2, "0")).join("");
    control.current = controlId;
    const supplements: string[] = [];
    setQueue({ steering: [], followUp: [] });
    setDelivered([]);
    setSettled(false);
    setNotices([]);
    noticesRef.current = [];
    const task: Task = {
      conversation, at: now, text, reference, referenceLabel,
      phase: "running", completed: 0, proposed: 0,
    };
    rememberTask(scope, task);
    const completed = new Set<string>();
    const requestedTrial = typeof context.trialId === "string" && Boolean(context.trialId);
    const markTrial = (receipt: NonNullable<ChatMessage["trialReceipt"]>) =>
      dispatch({ type: "trialReceipt", conversation, id: `u-${now}`, receipt });
    dispatch({ type: "send", message: {
      id: `u-${now}`, role: "user", referenceLabel, reference, content: text, createdAt: now, status: "ok",
      trialReceipt: requestedTrial ? { status: "pending" } : undefined,
    } });
    let streamed = "";
    const blocked = new Map<string, string>();
    const proposals = new Map<string, string>();
    const conflict = reference.startsWith("module:")
      ? "引用的是模块模板，未提交草稿提案。要编辑实例，请改为引用具体指标或内容块。"
      : "提案与引用的内容块不一致，已拦截该操作，请重新选择。";
    const reply = (
      content: string,
      status: ChatMessage["status"],
      /** 这一轮的后端事实：实际模型、降级、会话是否新建（#539 / #537）。 */
      meta?: Pick<ChatMessage, "model" | "thinkingLevel" | "modelFallback" | "requestedModel" | "restarted" | "notices">,
    ) => {
      if (active.current !== conversation) return;
      if (status === "ok") rememberTask(scope, null);
      if (status === "error" || status === "stopped") rememberTask(scope, { ...task, phase: status });
      dispatch({ type: "reply", conversation, message: {
        id: `a-${now}`, role: "assistant", content, createdAt: Date.now(), status, supplements: [...supplements], ...meta,
      } });
    };
    try {
      await chatWithAIStream(
        { conversationId: conversation, text, profile: profile || undefined, context: { ...context, referenceLabel, controlId } },
        {
          onQueue: q => { if (control.current === controlId) setQueue(q); },
          onSettled: () => { if (control.current === controlId) setSettled(true); },
          onNotice: notice => {
            if (control.current !== controlId) return;
            noticesRef.current = replaceNotice(noticesRef.current, notice);
            setNotices(noticesRef.current);
          },
          onSupplement: text => {
            if (control.current !== controlId) return;
            supplements.push(text);
            setDelivered([...supplements]);
          },
          onDelta: (delta) => {
            streamed += delta;
            flushSync(() => reply(streamed, "pending"));
          },
          onDraftOp: (op) => {
            if (active.current !== conversation) return;
            if (controller.signal.aborted || (op.stepId && proposals.has(op.stepId))) return;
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
              proposals.set(op.stepId, operationId);
              task.proposed = proposals.size;
              rememberTask(scope, task);
              dispatch({ type: "receipt", conversation, stepId: op.stepId, operationId });
            }
          },
          onToolStep: (step) => {
            if (active.current !== conversation) return;
            const operationId = proposals.get(step.stepId);
            const entry = operationId ? { ...step, operationId } : step;
            const refusal = blocked.get(step.stepId);
            if (step.state === "done" && !refusal) {
              completed.add(step.stepId);
              task.completed = completed.size;
              rememberTask(scope, task);
            }
            dispatch({ type: "step", conversation, step: refusal !== undefined
              ? { ...entry, state: "failed", error: refusal } : entry });
          },
          onDone: (final) => {
            if (requestedTrial) markTrial(final.trialReceipt ?? { status: "unconfirmed", reason: "missing_receipt" });
            reply(blocked.size ? Array.from(new Set(blocked.values())).join("；")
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
            thinkingLevel: final.thinkingLevel,
            modelFallback: final.modelFallback,
            requestedModel: final.requestedModel,
            restarted: final.restarted,
            notices: final.notices ?? settleNotices(noticesRef.current),
          });
          },
          onError: (msg) => {
            if (requestedTrial) markTrial({ status: streamed ? "unconfirmed" : "not_sent", reason: "request_failed" });
            reply(streamed ? `${streamed}\n\n（中断：${msg}）` : `请求失败：${msg}`, "error", {
              notices: settleNotices(noticesRef.current),
            });
          },
          signal: controller.signal,
          onAborted: () => {
            if (requestedTrial) markTrial({ status: "unconfirmed", reason: "cancelled" });
            reply(streamed ? `${streamed}\n\n（已停止，上面是中断前的内容）` : "（已停止）", "stopped", {
              notices: settleNotices(noticesRef.current),
            });
          },
        },
      );
    } catch (error) {
      const raw = error instanceof Error ? error.message : String(error);
      if (requestedTrial) markTrial({ status: streamed ? "unconfirmed" : "not_sent", reason: "request_failed" });
      const msg = /"detail"\s*:\s*"([^"]*)"/.exec(raw)?.[1] ?? raw;
      reply(streamed ? `${streamed}\n\n（中断：${msg}）` : `请求失败：${msg}`, "error", {
        notices: settleNotices(noticesRef.current),
      });
    } finally {
      if (control.current === controlId) control.current = "";
      setNotices([]);
      if (abortRef.current === controller) abortRef.current = null;
      if (inFlight.current === conversation) inFlight.current = null;
      dispatch({ type: "finish", conversation, stopped: controller.signal.aborted });
    }
  };

  const cancel = () => {
    abortRef.current?.abort();
  };

  return {
    ...state, send, draft, cancel, queue, settled, delivered, notices,
    enqueue: (action: "steer" | "followUp" | "clear", text: string) => {
      if (!control.current || active.current !== conversation) throw new Error("当前任务已结束");
      return changeQueue(conversation, control.current, action, text);
    },
    reset: () => {
      draft.current = { text: "", resuming: false };
      abortRef.current?.abort();
      active.current = conversationFor(scope, true);
      dispatch({ type: "reset", conversation: active.current });
    },
  };
}
