import type { DraftOp } from "../api";
import type { Receipt } from "../useDraftOps";
import type { ChatMessage } from "./types";

function proposalKey(op: DraftOp) {
  const fields = Object.entries(op).filter(([key]) =>
    !["stepId", "summary", "sectionTitle", "chapterTitle"].includes(key));
  return JSON.stringify(Object.fromEntries(fields), (_, value) => {
    if (value === null || typeof value !== "object" || Array.isArray(value)) return value;
    return Object.fromEntries(Object.keys(value).sort().map(key => [key, value[key]]));
  });
}

export function createProposalGuard() {
  const keys = new WeakMap<object, string>();
  return (
    op: DraftOp,
    getPending: () => readonly { id: string }[],
    apply: (op: DraftOp) => string | undefined,
  ) => {
    const before = getPending();
    const key = proposalKey(op);
    if (before.some(item => keys.get(item) === key)) {
      return { refusal: "已有一项相同提案等待审阅。本轮未重复提交，请处理原提案。" };
    }
    const count = before.length;
    const refusal = apply(op);
    if (refusal) return { refusal };
    const proposal = getPending()[count];
    if (proposal) keys.set(proposal, key);
    return proposal?.id;
  };
}

export function relevantReceipts(
  rows: readonly Receipt[], stepByOp: Map<string, string>, sectionId?: string, blockIndex?: number,
) {
  const seen = new Set<string>();
  const steps = new Set<string>();
  const current = [];
  for (let i = rows.length - 1; i >= 0; i--) {
    const row = rows[i];
    const stepId = stepByOp.get(row.id);
    if (seen.has(row.id) || (stepId && steps.has(stepId))) continue;
    seen.add(row.id);
    if (stepId) steps.add(stepId);
    const target = row.targetId;
    const exact = sectionId && blockIndex !== undefined && target === sectionId + ":" + blockIndex;
    const related = sectionId && (target === sectionId || target.endsWith(":" + sectionId) || target.startsWith(sectionId + ":"));
    const priority: number = current.length < 4 ? 4 : exact ? 3 : related ? 2 : row.status === "待审" ? 1 : 0;
    current.push({ i, priority, receipt: { ...row, stepId } });
  }
  return current.sort((a, b) => a.priority - b.priority || a.i - b.i).map(item => item.receipt);
}

const readTools = new Set([
  "list_modules", "list_metrics", "get_report_structure", "get_metric_definition",
  "list_reports", "list_report_files", "check_metric_plan",
]);

export function replyStatus(message: ChatMessage) {
  if (message.role !== "assistant" || message.status !== "ok") return "";
  const steps = message.steps ?? [];
  if (steps.some(step => step.operationId)) return "";
  if (!steps.length) return message.historical ? "历史文字回复 · 未记录提案" : "仅文字回复 · 未提交提案";
  if (steps.some(step => step.state === "done" && !readTools.has(step.tool))) {
    return message.historical ? "历史工具记录 · 本次未重放，请以当前待审项为准" : "";
  }
  if (steps.some(step => step.state === "failed")) return "工具未成功 · 未提交提案";
  return "仅查询 · 未提交提案";
}

export function replyWarnings(message: ChatMessage) {
  const warnings: string[] = [];
  if (message.modelFallback) {
    const reason = message.requestedModel ? `（请求的 ${message.requestedModel} 不可用）` : "";
    warnings.push(`实际用 ${message.model || "其他模型"}${reason}`);
  }
  if (message.restoredTurns) {
    warnings.push(`已接上最近 ${message.restoredTurns} 轮普通对话；临时试跑及待审操作不自动恢复`);
  } else if (message.restarted) {
    warnings.push("旧会话已回收，没有可恢复的已完成对话");
  }
  return warnings;
}
