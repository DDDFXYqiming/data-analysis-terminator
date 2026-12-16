import { useCallback, useMemo, useRef, useState } from "react";
import type { Block } from "./types";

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
};

export type Receipt = {
  id: string;
  kind: DraftOperation["kind"];
  targetId: string;
  source: OpSource;
  status: "待审" | "已应用" | "已拒绝" | "已撤销" | "已保存" | "无变化";
  title?: string;
};

const MAX_HISTORY = 50;
let seq = 0;
const nextOperationId = () => `op-${Date.now().toString(36)}-${++seq}`;

export function useDraftOps(context: () => DraftContext, onReview: (signal: ReviewSignal | null) => void) {
  const [receipts, setReceipts] = useState<Receipt[]>([]);
  const updateStatus = useCallback((ids: string[], status: Receipt["status"]) => {
    setReceipts((prev) => prev.map((r) => ids.includes(r.id) ? { ...r, status } : r));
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
    updateStatus(entry.ids ?? [entry.op.operationId], "已撤销");
    redoStack.current.push(entry);
    onReview(entry.target ? { target: entry.target, reverse: true } : null);
    syncFlags();
    return entry.before;
  }, [syncFlags, updateStatus, onReview]);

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
    updateStatus(entry.ids ?? [entry.op.operationId], "已应用");
    undoStack.current.push(entry);
    onReview(entry.target ? { target: entry.target, reverse: false } : null);
    syncFlags();
    return entry.after;
  }, [syncFlags, updateStatus, onReview]);

  const reset = useCallback((keepReceipts = false) => {
    undoStack.current = [];
    redoStack.current = [];
    turn.current = 0;
    onReview(null);
    if (keepReceipts) {
      setReceipts(prev => prev.map(r => r.status === "已应用" ? { ...r, status: "已保存" } : r));
    } else setReceipts([]);
    updatePending([]);
    syncFlags();
  }, [syncFlags, updatePending, onReview]);

  const nextTurn = useCallback(() => { turn.current += 1; }, []);
  const propose = useCallback((item: Omit<PendingChange, "id" | "turn" | "at">) => {
    const entry = { ...item, id: nextOperationId(), turn: turn.current, at: Date.now() };
    const title = item.kind === "updateBlock" ? item.fields?.find(field => field.key === "title")?.to
      : ["addSection", "addChapter", "renameNode"].includes(item.kind) ? item.after : undefined;
    setReceipts((prev) => [...prev, {
      id: entry.id, kind: entry.kind, targetId: entry.targetId, source: "ai", status: "待审",
      title: typeof title === "string" ? title.slice(0, 100) : undefined,
    }]);
    updatePending([...pendingRef.current, entry]);
    return entry.id;
  }, [updatePending]);

  const reject = useCallback((id: string) => {
    if (pendingRef.current.some((p) => p.id === id)) updateStatus([id], "已拒绝");
    updatePending(pendingRef.current.filter((p) => p.id !== id));
  }, [updatePending, updateStatus]);
  const rejectTurn = useCallback((n: number) => {
    updateStatus(pendingRef.current.filter((p) => p.turn === n).map((p) => p.id), "已拒绝");
    updatePending(pendingRef.current.filter((p) => p.turn !== n));
  }, [updatePending, updateStatus]);

  // 逐项接受各占一步，全部接受只占一步。所有计算都基于前一项的结果。
  const accept = useCallback((
    selection: string | number, snapshot: Snapshot,
    locate: (items: PendingChange[], before: DraftSnapshot, after: DraftSnapshot) => ReviewTarget | undefined,
  ) => {
    const matches = (p: PendingChange) => typeof selection === "number" ? p.turn === selection : p.id === selection;
    const items = pendingRef.current.filter(matches);
    if (!items.length) return null;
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
    if (!changed) return null;
    const first = items[0];
    record({
      ids, before, after, target,
      op: {
        operationId: first.id, kind: first.kind, targetId: first.targetId, source: "ai",
        turn: first.turn, at: Date.now(),
        summary: items.length === 1 ? first.summary : `第 ${first.turn} 轮的 ${items.length} 项改动`,
      },
    });
    onReview(target ? { target, reverse: false } : null);
    return after;
  }, [record, updatePending, updateStatus, onReview]);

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
    updateStatus(removed.flatMap((e) => e.ids ?? [e.op.operationId]), "已撤销");
    redoStack.current.push(...removed.reverse());
    syncFlags();
    return before;
  }, [rejectTurn, syncFlags, updateStatus, onReview]);

  const pendingTurns = useMemo(
    () => Array.from(new Set(pending.map((p) => p.turn))).sort((a, b) => a - b), [pending],
  );
  return {
    run, undo, redo, undoAccepted, undoableIds: undoable(), reset, nextTurn, context, nextUndo, nextRedo,
    canUndo: Boolean(nextUndo), canRedo: Boolean(nextRedo), changeCount,
    receipts, pending, getPending, propose, accept, reject, acceptTurn: accept, rejectTurn, undoRound, pendingTurns,
  };
}
