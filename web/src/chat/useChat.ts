import { useEffect, useLayoutEffect, useReducer, useRef, useState } from "react";
import { flushSync } from "react-dom";
import { changeQueue, chatWithAIStream, fetchChatHistory } from "../api";
import type { DraftOp } from "../api";
import type { ChatMessage, ChatQueueAction, ChatQueueState } from "./types";
import type { ChatDraft, ChatImageTurn } from "./chatImages";
import { conversationFor, rememberTask, recoverTask, unfinishedTask, type Task } from "./task";
import { emptyChat, reduceChat, replyDetails, type ReplyDetails } from "./state";
import { finalNotices, replaceNotice, settleNotices, type ChatNotice } from "./notices";
import { traceEvent, type ChatTrace } from "./telemetry";
import { addDesignCard, type DesignCard } from "./designCards";

export function useChat(profile: string, design = false, enabled = true) {
  const scope = design ? `design/${profile}` : profile;
  const historyProfile = design ? "" : profile;
  const [state, dispatch] = useReducer(reduceChat, undefined, () => emptyChat(conversationFor(scope)));
  const { conversation } = state;
  const draft = useRef<ChatDraft>({ text: "", resuming: false });
  const active = useRef(conversation);
  const control = useRef("");
  const [queue, setQueue] = useState<ChatQueueState>({ steering: [], followUp: [] });
  const [delivered, setDelivered] = useState<string[]>([]);
  const [settled, setSettled] = useState(false);
  const [notices, setNotices] = useState<ChatNotice[]>([]);
  const [compacting, setCompacting] = useState(false);
  const [compactFeedback, setCompactFeedback] = useState("");
  const inFlight = useRef<string | null>(null);
  const abortRef = useRef<AbortController | null>(null);
  const stopPending = useRef("");
  const stopUnconfirmed = useRef("");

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
    setCompacting(false);
    setCompactFeedback("");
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
            const m = row.referenceLabel ? null : /^【([^】]*)】\n([\s\S]*)$/.exec(row.text || "");
            const userMessage: ChatMessage = {
              id: `t-u-${i}`, role: "user",
              referenceLabel: row.referenceLabel ?? m?.[1],
              reference: design ? "plan" : m ? "auto" : undefined,
              content: m ? m[2] : row.text || "",
              imageCount: row.imageCount,
              createdAt, status: "ok",
            };
            messages.push(userMessage);
            previousUser = userMessage;
          } else {
            if (row.trialReceipt && previousUser) previousUser.trialReceipt = row.trialReceipt;
            messages.push({
              id: `t-a-${i}`, role: "assistant", content: row.content || "", historical: true,
              createdAt, status: "ok",
              ...replyDetails(row),
              supplements: row.supplements,
              steps: row.steps?.map(({ id, tool, state, ms, error, summary }) => ({ stepId: id, tool, state, ms, error, summary })),
            });
          }
        });
      }
      if (task) recoverTask(messages, task);
      if (messages.length) dispatch({ type: "hydrate", conversation, messages });
    })();
    return () => { alive = false; };
  }, [scope, conversation, enabled, historyProfile, design]);

  const send = async (
    text: string,
    profile: string,
    context: Record<string, unknown>,
    onDraftOp: (op: DraftOp, trace?: ChatTrace) => string | undefined | false | { refusal: string },
    referenceLabel: string,
    reference: string,
    attachment?: ChatImageTurn,
  ) => {
    if (state.busy || inFlight.current === conversation || active.current !== conversation) return;
    inFlight.current = conversation;
    const controller = new AbortController();
    abortRef.current = controller;
    const now = Date.now();
    const controlId = Array.from(crypto.getRandomValues(new Uint8Array(16)), n => n.toString(16).padStart(2, "0")).join("");
    control.current = controlId;
    const supplements: string[] = [];
    let cards: DesignCard[] = [];
    setQueue({ steering: [], followUp: [] });
    setDelivered([]);
    setSettled(false);
    setNotices([]);
    let turnNotices: ChatNotice[] = [];
    const task: Task = {
      conversation, at: now, text, reference, referenceLabel,
      imageCount: attachment?.images.length,
      phase: "running", completed: 0, proposed: 0,
    };
    rememberTask(scope, task);
    const completed = new Set<string>();
    const requestedTrial = typeof context.trialId === "string" && Boolean(context.trialId);
    const markTrial = (receipt: NonNullable<ChatMessage["trialReceipt"]>) =>
      dispatch({ type: "trialReceipt", conversation, id: `u-${now}`, receipt });
    dispatch({ type: "send", message: {
      id: `u-${now}`, role: "user", referenceLabel, reference, content: text, createdAt: now, status: "ok",
      imageCount: attachment?.images.length,
      trialReceipt: requestedTrial ? { status: "pending" } : undefined,
    } });
    let streamed = "";
    let stoppedByProvider = false;
    let trace: ChatTrace | undefined;
    const blocked = new Map<string, string>();
    const proposals = new Map<string, string>();
    const conflict = reference.startsWith("module:")
      ? "引用的是模块模板，未提交草稿提案。要编辑实例，请改为引用具体指标或内容块。"
      : "提案与引用的内容块不一致，已拦截该操作，请重新选择。";
    const reply = (
      content: string,
      status: ChatMessage["status"],
      meta?: ReplyDetails,
    ) => {
      if (active.current !== conversation) return;
      if (status === "ok") {
        rememberTask(scope, null);
        if (attachment?.images.length) {
          draft.current.attachments = [];
          draft.current.imageService = undefined;
        }
      } else if ((attachment?.images.length || context.designAnswer && (status === "error" || status === "stopped")) && !draft.current.text) {
        draft.current.text = text;
      }
      if (status === "error" || status === "stopped") rememberTask(scope, { ...task, phase: status });
      dispatch({ type: "reply", conversation, message: {
        id: `a-${now}`, role: "assistant", content, createdAt: Date.now(), status, supplements: [...supplements], cards: status === "error" || status === "stopped" ? undefined : cards, ...meta,
      } });
    };
    try {
      await chatWithAIStream(
        { conversationId: conversation, text, profile: profile || undefined, context: { ...context, referenceLabel, controlId }, ...attachment },
        {
          onTrace: value => { trace = value; },
          onQueue: q => { if (control.current === controlId) setQueue(q); },
          onUiCard: card => {
            if (control.current !== controlId || controller.signal.aborted) return;
            const previous = cards;
            cards = addDesignCard(cards, card, (context.uiCards as {scope?: string} | undefined)?.scope, controlId);
            if (cards !== previous) reply(streamed, "pending");
          },
          onSettled: () => { if (control.current === controlId) setSettled(true); },
          onNotice: notice => {
            if (control.current !== controlId) return;
            turnNotices = replaceNotice(turnNotices, notice);
            setNotices(turnNotices);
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
            traceEvent({ trace, event: "proposal_received", stepId: op.stepId });
            if (active.current !== conversation) return;
            if (controller.signal.aborted || stopPending.current === controlId || (op.stepId && proposals.has(op.stepId))) {
              traceEvent({ trace, event: "proposal_blocked", stepId: op.stepId, outcome: "duplicate_or_cancelled" });
              return;
            }
            const { savedSectionId: sid, ...operation } = op as DraftOp & { savedSectionId?: unknown };
            const proposalTrace = trace && operation.kind === "addSection"
              && typeof sid === "string" && /^ai_section_[a-f0-9]{32}$/.test(sid)
              ? { ...trace, savedLayout: { conversationId: conversation, sectionId: sid } } : trace;
            const operationId = onDraftOp(operation, proposalTrace);
            if (operationId === false) {
              blocked.set(op.stepId ?? "", conflict);
              traceEvent({ trace, event: "proposal_blocked", stepId: op.stepId, outcome: "frontend_rejected" });
              return;
            }
            if (operationId && typeof operationId === "object" && "refusal" in operationId) {
              blocked.set(op.stepId ?? "", operationId.refusal);
              traceEvent({ trace, event: "proposal_blocked", stepId: op.stepId, outcome: "frontend_conflict" });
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
            traceEvent({ trace, event: "turn_finished", outcome: "ok" });
            if (requestedTrial) markTrial(final.trialReceipt ?? { status: "unconfirmed", reason: "missing_receipt" });
            const content = blocked.size ? Array.from(new Set(blocked.values())).join("；")
              : final.content || streamed || "（模型返回了空内容）";
            reply(content, "ok", replyDetails(final, turnNotices));
          },
          onError: (msg) => {
            traceEvent({ trace, event: "turn_finished", outcome: "error" });
            if (requestedTrial) markTrial({ status: streamed ? "unconfirmed" : "not_sent", reason: "request_failed" });
            reply(streamed ? `${streamed}\n\n（中断：${msg}）` : `请求失败：${msg}`, "error", {
              notices: finalNotices(turnNotices),
            });
          },
          signal: controller.signal,
          onAborted: () => {
            stoppedByProvider = true;
            traceEvent({ trace, event: "turn_finished", outcome: "cancelled" });
            if (requestedTrial) markTrial({ status: "unconfirmed", reason: "cancelled" });
            const status = stopUnconfirmed.current === controlId ? "已停止本页接收，未确认后台已停止" : "已停止";
            reply(streamed ? `${streamed}\n\n（${status}，上面是中断前的内容）` : `（${status}）`, "stopped", {
              notices: settleNotices(turnNotices),
            });
          },
        },
      );
    } catch (error) {
      traceEvent({ trace, event: "turn_finished", outcome: "error" });
      const raw = error instanceof Error ? error.message : String(error);
      if (requestedTrial) markTrial({ status: streamed ? "unconfirmed" : "not_sent", reason: "request_failed" });
      const msg = /"detail"\s*:\s*"([^"]*)"/.exec(raw)?.[1] ?? raw;
      reply(streamed ? `${streamed}\n\n（中断：${msg}）` : `请求失败：${msg}`, "error", {
        notices: finalNotices(turnNotices),
      });
    } finally {
      if (control.current === controlId) {
        control.current = "";
        setNotices([]);
      }
      if (stopPending.current === controlId) stopPending.current = "";
      if (stopUnconfirmed.current === controlId) stopUnconfirmed.current = "";
      if (abortRef.current === controller) abortRef.current = null;
      if (inFlight.current === conversation) inFlight.current = null;
      dispatch({ type: "finish", conversation, stopped: controller.signal.aborted || stoppedByProvider });
    }
  };

  const compact = async () => {
    if (design || state.busy || inFlight.current === conversation || active.current !== conversation) return;
    const controller = new AbortController();
    const turn = Array.from(crypto.getRandomValues(new Uint8Array(16)), n => n.toString(16).padStart(2, "0")).join("");
    inFlight.current = conversation;
    abortRef.current = controller;
    control.current = turn;
    setCompacting(true);
    setSettled(false);
    setCompactFeedback("");
    setNotices([]);
    const show = (text: string) => {
      if (control.current === turn) setCompactFeedback(text);
    };
    try {
      await chatWithAIStream({conversationId: conversation, profile: profile || undefined, text: "",
        context: {controlId: turn}, maintenance: "compact"}, {
        signal: controller.signal,
        onNotice: notice => { if (control.current === turn) setNotices(v => replaceNotice(v, notice)); },
        onDone: final => show(final.content),
        onAborted: () => show(stopUnconfirmed.current === turn ? "已停止本页接收，未确认后台已停止。" : "已停止压缩。"),
        onError: show,
      });
    } finally {
      if (control.current === turn) {
        control.current = "";
        setNotices([]);
        setCompacting(false);
      }
      if (abortRef.current === controller) abortRef.current = null;
      if (inFlight.current === conversation) inFlight.current = null;
      if (stopPending.current === turn) stopPending.current = "";
      if (stopUnconfirmed.current === turn) stopUnconfirmed.current = "";
    }
  };

  const cancel = () => {
    const turn = control.current;
    const current = abortRef.current;
    if (!turn || !current || stopPending.current === turn) return;
    stopPending.current = turn;
    setSettled(true);
    void changeQueue(conversation,turn,"stop","",AbortSignal.timeout(2200))
      .then(result => { if (!result.ok) stopUnconfirmed.current = turn; })
      .catch(() => { if (control.current === turn) stopUnconfirmed.current = turn; })
      .finally(() => {
        if (abortRef.current === current && control.current === turn) current.abort();
      });
  };

  return {
    ...state, send, draft, cancel, queue, settled, delivered, notices, compact, compacting, compactFeedback,
    enqueue: (action: ChatQueueAction, text: string, messageId?: string) => {
      if (!control.current || active.current !== conversation) {
        throw new Error(action === "withdraw" ? "这条追问已不在等待队列，不能撤回。" : "当前任务已结束");
      }
      return changeQueue(conversation, control.current, action, text, undefined, messageId);
    },
    reset: () => {
      draft.current = { text: "", resuming: false };
      abortRef.current?.abort();
      active.current = conversationFor(scope, true);
      setCompacting(false);
      setCompactFeedback("");
      dispatch({ type: "reset", conversation: active.current });
    },
  };
}
