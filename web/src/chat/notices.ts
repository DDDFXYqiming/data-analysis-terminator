export type ChatNotice =
  | {
      kind: "retry";
      state: "waiting" | "recovered" | "exhausted" | "stopped";
      attempt: number;
      maxAttempts?: number;
      delayMs?: number;
    }
  | {
      kind: "compact";
      state: "running" | "done" | "failed" | "stopped";
      reason: "manual" | "threshold" | "overflow";
      willRetry?: boolean;
    };

export function isChatNotice(value: unknown): value is ChatNotice {
  if (!value || typeof value !== "object") return false;
  const item = value as Record<string, unknown>;
  if (typeof item.state !== "string") return false;
  if (item.kind === "retry") {
    return ["waiting", "recovered", "exhausted", "stopped"].includes(item.state)
      && typeof item.attempt === "number" && Number.isSafeInteger(item.attempt) && item.attempt >= 0;
  }
  if (item.kind === "compact") {
    return ["running", "done", "failed", "stopped"].includes(item.state)
      && typeof item.reason === "string" && ["manual", "threshold", "overflow"].includes(item.reason);
  }
  return false;
}

export function finalNotices(value: unknown): ChatNotice[] | undefined {
  if (!Array.isArray(value)) return undefined;
  return value.filter(isChatNotice).filter(n => n.state !== "waiting" && n.state !== "running");
}

export function noticeText(notice: ChatNotice): string {
  if (notice.kind === "retry") {
    if (notice.state === "waiting") {
      const count = notice.maxAttempts ? `（第 ${notice.attempt}/${notice.maxAttempts} 次）` : "";
      const wait = notice.delayMs ? `，约 ${Math.max(1, Math.ceil(notice.delayMs / 1000))} 秒后再试` : "";
      return `模型请求失败，正在自动重试${count}${wait}。`;
    }
    if (notice.state === "recovered") return "模型请求已恢复。";
    if (notice.state === "exhausted") return "模型的自动重试用尽，本轮未恢复。可稍后手动重试。";
    return "已取消自动重试。";
  }
  if (notice.state === "running") return "对话较长，正在压缩早前内容…";
  if (notice.state === "done") return "对话较长，已压缩早前内容，后续仍会接着当前任务。";
  if (notice.state === "stopped") return "已停止对话压缩。";
  return notice.willRetry ? "早前对话压缩失败，将继续重试。" : "早前对话压缩失败，当前回答继续生成。";
}

export function replaceNotice(notices: ChatNotice[], notice: ChatNotice): ChatNotice[] {
  return [...notices.filter(item => !(item.kind === notice.kind && ["waiting", "running"].includes(item.state))), notice];
}

export function settleNotices(notices: ChatNotice[]): ChatNotice[] {
  return notices.map((notice): ChatNotice => {
    if (notice.kind === "retry" && notice.state === "waiting") return { ...notice, state: "stopped" };
    if (notice.kind === "compact" && notice.state === "running") return { ...notice, state: "stopped" };
    return notice;
  });
}
