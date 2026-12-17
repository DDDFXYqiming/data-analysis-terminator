import type { ChatMessage } from "./types";

const key = (profile: string) => "terminator.chat.v2/" + encodeURIComponent(profile);
const taskKey = (profile: string) => key(profile) + "/unfinished";
const maxAge = 24 * 60 * 60 * 1000;

export function conversationFor(profile: string, reset = false) {
  const fresh = `c-${Date.now()}-${Math.random().toString(36).slice(2, 10)}`;
  try {
    const saved = sessionStorage.getItem(key(profile));
    if (!reset && saved && /^[A-Za-z0-9._-]{1,120}$/.test(saved)) return saved;
    sessionStorage.setItem(key(profile), fresh);
    sessionStorage.removeItem(taskKey(profile));
  } catch {
    return fresh;
  }
  return fresh;
}

export type Task = {
  conversation: string;
  at: number;
  text: string;
  reference: string;
  referenceLabel: string;
  imageCount?: number;
  phase: "running" | "stopped" | "error";
  completed: number;
  proposed: number;
};

export function rememberTask(profile: string, task: Task | null) {
  try {
    if (task) sessionStorage.setItem(taskKey(profile), JSON.stringify(task));
    else sessionStorage.removeItem(taskKey(profile));
  } catch {
    return;
  }
}

export function unfinishedTask(profile: string, conversation: string): Task | undefined {
  try {
    const raw = sessionStorage.getItem(taskKey(profile));
    if (!raw) return;
    const t = JSON.parse(raw);
    const age = Date.now() - t.at;
    if (t.conversation === conversation && age >= 0 && age < maxAge &&
        typeof t.text === "string" && (t.text.trim() || (Number.isInteger(t.imageCount) && t.imageCount > 0 && t.imageCount <= 4))
        && typeof t.reference === "string" &&
        typeof t.referenceLabel === "string" && ["running", "stopped", "error"].includes(t.phase) &&
        Number.isSafeInteger(t.completed) && Number.isSafeInteger(t.proposed)) return t;
  } catch {
    return;
  }
  rememberTask(profile, null);
}

export function retryRequest(message: ChatMessage | undefined, busy = false) {
  if (busy || message?.role !== "user" || message.imageCount) return;
  return { text: message.content, reference: message.reference ?? "none" };
}

export function recoverTask(messages: ChatMessage[], task: Task) {
  const last = messages[messages.length - 1];
  const user: ChatMessage = {
    id: "task-" + task.at, role: "user", content: task.text, referenceLabel: task.referenceLabel,
    reference: task.reference.startsWith("block-") ? "expired" : task.reference,
    createdAt: task.at, status: "ok",
    imageCount: task.imageCount,
  };
  if (last?.role === "user" && last.content === user.content && last.referenceLabel === user.referenceLabel) {
    messages[messages.length - 1] = user;
  } else messages.push(user);
  const state = task.phase === "stopped" ? "上次手动停止了任务" : "上次对话中断";
  const progress = task.completed || task.proposed
    ? `，工具完成 ${task.completed} 步，收到 ${task.proposed} 项提案` : "";
  const hint = user.reference === "expired" ? "请重新选择要引用的内容块。" : "";
  messages.push({
    id: "interrupted-" + task.at, role: "assistant", createdAt: task.at, status: "stopped",
    content: `${state}${progress}。已找回原需求，未重放操作。请核对已保存内容，未保存的编辑和提案不会自动恢复。${hint}`,
  });
}
