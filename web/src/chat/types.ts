import type { ChatNotice } from "./notices";
import type { DesignCard } from "./designCards";

export type ChatRole = "user" | "assistant";

export type ChatQueueAction = "steer" | "followUp" | "clear" | "withdraw";
export type ChatQueueState = {
  steering: string[];
  followUp: string[];
  followUpIds?: string[];
  delivering?: string | null;
};

export type TrialReceipt = {
  status: "pending" | "attached" | "not_attached" | "not_sent" | "unconfirmed";
  reason?: string;
};

export interface ChatMessage {
  id: string;
  role: ChatRole;
  content: string;
  imageCount?: number;
  historical?: boolean;
  supplements?: string[];
  reference?: string;
  referenceLabel?: string;
  trialReceipt?: TrialReceipt;
  createdAt: number;
  status?: "ok" | "error" | "stopped" | "pending";
  steps?: { stepId: string; tool: string; state: "running" | "done" | "failed" | "stopped"; target?: string; summary?: string; stage?: string; operationId?: string; ms?: number; error?: string | null }[];
  model?: string | null;
  thinkingLevel?: string | null;
  modelFallback?: boolean;
  requestedModel?: string | null;
  restarted?: boolean;
  restoredTurns?: number;
  notices?: ChatNotice[];
  cards?: DesignCard[];
}
