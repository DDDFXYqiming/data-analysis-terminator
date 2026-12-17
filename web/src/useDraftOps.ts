import { useCallback, useMemo, useRef, useState } from "react";
import type { Block } from "./types";
import { traceEvent, type ChatTrace, type TraceEventName } from "./chat/telemetry";

export type OpSource = "manual" | "ai";

export type DraftOperation = {
  operationId: string;
  kind:
    | "updateBlock"
    | "addBlock"
    | "removeBlock"
    | "moveBlock"
    | "duplicateBlock"
    | "renameNode"
    | "addChapter"
    | "addSection"
    | "deleteChapter"
    | "deleteSection"
    | "reorder";
  source: OpSource;
  targetId: string;
  summary: string;
  turn: number;
  at: number;
  trace?: ChatTrace;
};

export type DraftSnapshot = {
  blocks: Record<string, Block[]>;
  structure: unknown;
};

export type DraftContext = {
  profileId: string;
  draftId: string;
  /** 预留给服务端修订号，目前保存接口不校验。 */
  baseRevision: string;
};

type Snapshot = () => DraftSnapshot;
export type ReviewTarget = {
  chapterId?: string;
  sectionId?: string;
  blockId?: string;
  title?: boolean;
};
export type ReviewSignal = { target: ReviewTarget; reverse: boolean };
type HistoryEntry = { target?: ReviewTarget; ids?: string[]; op: DraftOperation; before: DraftSnapshot; after: DraftSnapshot };
type Action = Pick<DraftOperation, "kind" | "targetId" | "summary">;

export type PendingChange = Action & {
  id: string;
  turn: number;
  at: number;
  before?: string;
  after?: string;
  movedSection?: string;
  fields?: { key: string; from: unknown; to: unknown }[];
  /** 只计算新快照。整批通过后才提交给 React，冲突抛错时保留原队列。 */
  apply: (snapshot: Snapshot) => DraftSnapshot;
  trace?: ChatTrace;
  stepId?: string;
};

export type Receipt = {
  id: string;
  kind: DraftOperation["kind"];
  targetId: string;
  source: OpSource;
  status: "待审" | "已应用" | "已拒绝" | "已撤销" | "已保存" | "无变化";
  title?: string;
  trace?: ChatTrace;
  stepId?: string;
};

const MAX_HISTORY = 50;
let seq = 0;
const nextOperationId = () => `op-${Date.now().toString(36)}-${++seq}`;

export function useDraftOps(context: () => DraftContext, onReview: (signal: ReviewSignal | null) => void) {
  const [receipts, setReceipts] = useState<Receipt[]>([]);
  const receiptsRef = useRef<Receipt[]>([]);
  receiptsRef.current = receipts;
  const updateStatus = useCallback((ids: string[], status: Receipt["status"]) => {
    setReceipts((prev) => {
      const next = prev.map((r) => ids.includes(r.id) ? { ...r, status } : r);
      receiptsRef.current = next;
      return next;
    });
  }, []);
  const undoStack = useRef<HistoryEntry[]>([]);
  const redoStack = useRef<HistoryEntry[]>([]);
  const turn = useRef(0);
  const [nextUndo, setNextUndo] = useState<DraftOperation | null>(null);
  const [nextRedo, setNextRedo] = useState<DraftOperation | null>(null);
  /** #21：属性面板顶部「待保存 N 处」——本会话里还没保存的改动步数 */
  const [changeCount, setChangeCount] = useState(0);
  const [pending, setPending] = useState<PendingChange[]>([]);
  const pendingRef = useRef<PendingChange[]>([]);
  const tracesById = useRef(new Map<string, { trace: ChatTrace; stepId?: string }>());

  const emit = useCallback((
    event: TraceEventName,
    id: string,
    trace?: ChatTrace,
    stepId?: string,
    extra?: { outcome?: string; operationId?: string; saveRequestId?: string },
  ) => {
    traceEvent({ trace, event, proposalId: id, stepId, draftId: context().draftId, ...extra });
  }, [context]);

  // 同一响应的多个事件可能在 React 下一次渲染前连续到达。
  const updatePending = useCallback((items: PendingChange[]) => {
    pendingRef.current = items;
    setPending(items);
  }, []);
  const getPending = useCallback((): readonly PendingChange[] => pendingRef.current, []);
  const syncFlags = useCallback(() => {
    const top = (stack: HistoryEntry[]) => stack[stack.length - 1]?.op ?? null;
    setNextUndo(top(undoStack.current));
    setNextRedo(top(redoStack.current));
    setChangeCount(undoStack.current.length);
  }, []);

  const record = useCallback((entry: HistoryEntry) => {
    undoStack.current.push(entry);
    if (undoStack.current.length > MAX_HISTORY) undoStack.current.shift();
    redoStack.current = [];
    syncFlags();
  }, [syncFlags]);

  const run = useCallback((meta: Action & { source?: OpSource }, apply: Snapshot, snapshot: Snapshot) => {
    const before = snapshot();
    const after = apply();
    const op: DraftOperation = {
      ...meta, source: meta.source ?? "manual", operationId: nextOperationId(),
      turn: meta.source === "ai" ? turn.current : 0, at: Date.now(),
    };
    if (op.kind === "renameNode" || op.kind === "addChapter" || op.kind === "addSection") {
      setReceipts((prev) => [...prev, {
        id: op.operationId, kind: op.kind, targetId: op.targetId, source: op.source, status: "已应用",
      }]);
    }
    record({ op, before, after });
    return op;
  }, [record]);

  const undo = useCallback(() => {
    const entry = undoStack.current.pop();
    if (!entry) return null;
    const ids = entry.ids ?? [entry.op.operationId];
    updateStatus(ids, "已撤销");
    if (entry.op.source === "ai") ids.forEach(id => {
      const ref = tracesById.current.get(id);
      emit("proposal_undone", id, entry.op.trace ?? ref?.trace, ref?.stepId);
    });
    redoStack.current.push(entry);
    onReview(entry.target ? { target: entry.target, reverse: true } : null);
    syncFlags();
    return entry.before;
  }, [emit, syncFlags, updateStatus, onReview]);

  const undoable = () => {
    const stack = undoStack.current;
    const top = stack[stack.length - 1];
    return top?.op.source === "ai" ? top.ids ?? [top.op.operationId] : [];
  };
  const undoAccepted = (id: string) => {
    if (!undoable().includes(id)) return null;
    return undo();
  };

  const redo = useCallback(() => {
    const entry = redoStack.current.pop();
    if (!entry) return null;
    const ids = entry.ids ?? [entry.op.operationId];
    updateStatus(ids, "已应用");
    if (entry.op.source === "ai") ids.forEach(id => {
      const ref = tracesById.current.get(id);
      emit("proposal_redone", id, entry.op.trace ?? ref?.trace, ref?.stepId);
    });
    undoStack.current.push(entry);
    onReview(entry.target ? { target: entry.target, reverse: false } : null);
    syncFlags();
    return entry.after;
  }, [emit, syncFlags, updateStatus, onReview]);

  const reset = useCallback((
    keepReceipts = false,
    savedWith?: { operationId?: string; saveRequestId?: string },
  ) => {
    if (keepReceipts) {
      receiptsRef.current.filter(r => r.source === "ai" && r.status === "已应用").forEach(r =>
        emit("proposal_saved", r.id, r.trace, r.stepId, savedWith));
    } else {
      pendingRef.current.forEach(p => emit("proposal_expired", p.id, p.trace, p.stepId));
    }
    undoStack.current = [];
    redoStack.current = [];
    turn.current = 0;
    onReview(null);
    if (keepReceipts) {
      const next = receiptsRef.current.map(r => r.status === "已应用" ? { ...r, status: "已保存" as const } : r);
      receiptsRef.current = next;
      setReceipts(next);
    } else {
      receiptsRef.current = [];
      setReceipts([]);
      tracesById.current.clear();
    }
    updatePending([]);
    syncFlags();
  }, [emit, syncFlags, updatePending, onReview]);

  const nextTurn = useCallback(() => { turn.current += 1; }, []);
  const propose = useCallback((
    item: Omit<PendingChange, "id" | "turn" | "at">,
    trace?: ChatTrace,
    stepId?: string,
  ) => {
    const entry = { ...item, trace, stepId, id: nextOperationId(), turn: turn.current, at: Date.now() };
    if (trace) tracesById.current.set(entry.id, { trace, stepId });
    const title = item.kind === "updateBlock" ? item.fields?.find(field => field.key === "title")?.to
      : ["addSection", "addChapter", "renameNode"].includes(item.kind) ? item.after : undefined;
    setReceipts((prev) => {
      const next = [...prev, {
        id: entry.id, kind: entry.kind, targetId: entry.targetId, source: "ai" as const, status: "待审" as const,
        title: typeof title === "string" ? title.slice(0, 100) : undefined, trace, stepId,
      }];
      receiptsRef.current = next;
      return next;
    });
    updatePending([...pendingRef.current, entry]);
    emit("proposal_pending", entry.id, trace, stepId);
    return entry.id;
  }, [emit, updatePending]);

  const reject = useCallback((id: string) => {
    const item = pendingRef.current.find((p) => p.id === id);
    if (item) {
      updateStatus([id], "已拒绝");
      emit("proposal_rejected", id, item.trace, item.stepId);
    } else {
      const ref = tracesById.current.get(id);
      if (ref) emit("proposal_expired", id, ref.trace, ref.stepId);
    }
    updatePending(pendingRef.current.filter((p) => p.id !== id));
  }, [emit, updatePending, updateStatus]);
  const rejectTurn = useCallback((n: number) => {
    const items = pendingRef.current.filter((p) => p.turn === n);
    updateStatus(items.map((p) => p.id), "已拒绝");
    items.forEach(p => emit("proposal_rejected", p.id, p.trace, p.stepId));
    updatePending(pendingRef.current.filter((p) => p.turn !== n));
  }, [emit, updatePending, updateStatus]);

  // 逐项接受各占一步，全部接受只占一步。所有计算都基于前一项的结果。
  const accept = useCallback((
    selection: string | number, snapshot: Snapshot,
    locate: (items: PendingChange[], before: DraftSnapshot, after: DraftSnapshot) => ReviewTarget | undefined,
  ) => {
    const matches = (p: PendingChange) => typeof selection === "number" ? p.turn === selection : p.id === selection;
    const items = pendingRef.current.filter(matches);
    if (!items.length) {
      if (typeof selection === "string") {
        const ref = tracesById.current.get(selection);
        if (ref) emit("proposal_expired", selection, ref.trace, ref.stepId);
      }
      return null;
    }
    const before = snapshot();
    const applied: PendingChange[] = [];
    const after = items.reduce((cur, item) => {
      const result = item.apply(() => cur);
      if (result !== cur) applied.push(item);
      return result;
    }, before);
    const ids = items.map((p) => p.id);
    const changed = JSON.stringify(before) !== JSON.stringify(after);
    const target = changed ? locate(applied, before, after) : undefined;
    updatePending(pendingRef.current.filter((p) => !matches(p)));
    updateStatus(ids, changed ? "已应用" : "无变化");
    const appliedIds = new Set(applied.map(p => p.id));
    items.forEach(p => emit(changed && appliedIds.has(p.id) ? "proposal_accepted" : "proposal_no_change", p.id, p.trace, p.stepId));
    if (!changed) return null;
    const first = items[0];
    record({
      ids, before, after, target,
      op: {
        operationId: first.id, kind: first.kind, targetId: first.targetId, source: "ai",
        turn: first.turn, at: Date.now(), trace: first.trace,
        summary: items.length === 1 ? first.summary : `第 ${first.turn} 轮的 ${items.length} 项改动`,
      },
    });
    onReview(target ? { target, reverse: false } : null);
    return after;
  }, [emit, record, updatePending, updateStatus, onReview]);

  const undoRound = useCallback((n: number) => {
    const stack = undoStack.current;
    const belongs = (e: HistoryEntry) => e.op.source === "ai" && e.op.turn === n;
    const first = stack.findIndex(belongs);
    // 快照不能越过手改或其他轮次。先检查整段，再决定是否动栈和待审队列。
    if (first >= 0 && !stack.slice(first).every(belongs)) {
      throw new Error("这轮之后还有手改或其他轮次的操作。已保留全部改动，请按顺序撤销，或只拒绝待审项。");
    }
    rejectTurn(n);
    if (first < 0) return null;
    const removed = stack.splice(first);
    const before = removed[0].before;
    const target = removed.find(entry => entry.target)?.target;
    onReview(target ? { target, reverse: true } : null);
    const removedIds = removed.flatMap((e) => e.ids ?? [e.op.operationId]);
    updateStatus(removedIds, "已撤销");
    removed.forEach(entry => (entry.ids ?? [entry.op.operationId]).forEach(id => {
      const ref = tracesById.current.get(id);
      emit("proposal_undone", id, entry.op.trace ?? ref?.trace, ref?.stepId);
    }));
    redoStack.current.push(...removed.reverse());
    syncFlags();
    return before;
  }, [emit, rejectTurn, syncFlags, updateStatus, onReview]);

  const pendingTurns = useMemo(
    () => Array.from(new Set(pending.map((p) => p.turn))).sort((a, b) => a - b), [pending],
  );
  return {
    run, undo, redo, undoAccepted, undoableIds: undoable(), reset, nextTurn, context, nextUndo, nextRedo,
    canUndo: Boolean(nextUndo), canRedo: Boolean(nextRedo), changeCount,
    restoreReceipts: (rows: Receipt[]) => {
      receiptsRef.current = rows;
      setReceipts(rows);
    },
    receipts, pending, getPending, propose, accept, reject, acceptTurn: accept, rejectTurn, undoRound, pendingTurns,
  };
}
