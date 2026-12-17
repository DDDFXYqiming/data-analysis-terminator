export type ChatTrace = {
  requestId: string;
  turnId: string;
  savedLayout?: { conversationId: string; sectionId: string };
};

export type TraceEventName =
  | "turn_finished"
  | "proposal_received"
  | "proposal_blocked"
  | "proposal_pending"
  | "proposal_accepted"
  | "proposal_rejected"
  | "proposal_no_change"
  | "proposal_undone"
  | "proposal_redone"
  | "proposal_saved"
  | "proposal_expired";

type Payload = {
  event: TraceEventName;
  requestId: string;
  turnId: string;
  proposalId?: string;
  stepId?: string;
  draftId?: string;
  saveRequestId?: string;
  operationId?: string;
  outcome?: string;
};

const queue: Payload[] = [];
let timer: ReturnType<typeof setTimeout> | undefined;
const hex32 = /^[a-f0-9]{32}$/;
const safeId = /^[A-Za-z0-9_.:-]{1,120}$/;

function safe(value: string | undefined, pattern: RegExp) {
  return value && pattern.test(value) ? value : undefined;
}

function takeEvents() {
  return queue.splice(0, 50).map(item => {
    const clean: Payload = { ...item };
    if (!safe(clean.proposalId, safeId)) delete clean.proposalId;
    if (!safe(clean.stepId, safeId)) delete clean.stepId;
    if (!safe(clean.draftId, safeId)) delete clean.draftId;
    if (!safe(clean.saveRequestId, hex32)) delete clean.saveRequestId;
    if (!safe(clean.operationId, hex32)) delete clean.operationId;
    if (clean.outcome && !/^[a-z_]{1,48}$/.test(clean.outcome)) delete clean.outcome;
    return clean;
  });
}

function flush() {
  timer = undefined;
  if (!queue.length) return;
  const events = takeEvents();
  const body = JSON.stringify({ events });
  void fetch("/api/chat/receipts", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body,
    keepalive: true,
  }).catch(() => {});
  if (queue.length && timer === undefined) timer = setTimeout(flush, 120);
}

export function traceEvent(input: {
  trace?: ChatTrace;
  event: TraceEventName;
  proposalId?: string;
  stepId?: string;
  draftId?: string;
  saveRequestId?: string;
  operationId?: string;
  outcome?: string;
}) {
  if (!input.trace || !hex32.test(input.trace.requestId) || !hex32.test(input.trace.turnId)) return;
  queue.push({
    event: input.event,
    requestId: input.trace.requestId,
    turnId: input.trace.turnId,
    proposalId: input.proposalId,
    stepId: input.stepId,
    draftId: input.draftId,
    saveRequestId: input.saveRequestId,
    operationId: input.operationId,
    outcome: input.outcome,
  });
  if (queue.length >= 20) flush();
  else if (timer === undefined) timer = setTimeout(flush, 120);
}

if (typeof window !== "undefined") {
  window.addEventListener("pagehide", () => {
    if (!queue.length) return;
    const events = takeEvents();
    const body = JSON.stringify({ events });
    if (!navigator.sendBeacon("/api/chat/receipts", new Blob([body], { type: "application/json" }))) {
      void fetch("/api/chat/receipts", { method: "POST", headers: { "Content-Type": "application/json" }, body, keepalive: true }).catch(() => {});
    }
  });
}
