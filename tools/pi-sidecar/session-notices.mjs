export function sessionNotice(event) {
  if (event.type === "auto_retry_start") {
    return {
      kind: "retry",
      state: "waiting",
      attempt: Number(event.attempt) || 0,
      maxAttempts: Number(event.maxAttempts) || 0,
      delayMs: Math.max(0, Number(event.delayMs) || 0),
    };
  }
  if (event.type === "auto_retry_end") {
    return {
      kind: "retry",
      state: event.success ? "recovered" : "exhausted",
      attempt: Number(event.attempt) || 0,
    };
  }
  if (event.type === "compaction_start") {
    return {
      kind: "compact",
      state: "running",
      reason: ["manual", "threshold", "overflow"].includes(event.reason) ? event.reason : "threshold",
    };
  }
  if (event.type === "compaction_end") {
    return {
      kind: "compact",
      state: event.aborted ? "stopped" : event.result ? "done" : "failed",
      reason: ["manual", "threshold", "overflow"].includes(event.reason) ? event.reason : "threshold",
      willRetry: Boolean(event.willRetry),
    };
  }
  return null;
}

export function recordedNotice(notice) {
  if (!notice || notice.state === "waiting" || notice.state === "running") return null;
  return notice;
}
