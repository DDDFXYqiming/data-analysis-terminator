/** 对话消息的类型定义。 */

import type { ChatNotice } from "./notices";

export type ChatRole = "user" | "assistant";

export type TrialReceipt = {
  status: "pending" | "attached" | "not_attached" | "not_sent" | "unconfirmed";
  reason?: string;
};

export interface ChatMessage {
  id: string;
  role: ChatRole;
  content: string;
  historical?: boolean;
  supplements?: string[];
  reference?: string;
  referenceLabel?: string;
  trialReceipt?: TrialReceipt;
  /** 毫秒时间戳 */
  createdAt: number;
  /** `pending` = 已经发出去、还没回；只在请求飞行期间出现 */
  status?: "ok" | "error" | "stopped" | "pending";
  steps?: { stepId: string; tool: string; state: "running" | "done" | "failed" | "stopped"; target?: string; summary?: string; stage?: string; operationId?: string; ms?: number; error?: string | null }[];
  /**
   * 这一轮实际用的模型（issue #539）。
   *
   * 后端一直在发 `model`，`api.ts` 也已经解析进 `onDone`，但 `useChat` 只取了
   * `final.content`，其余全丢。于是回答变差时用户只能怪「AI 笨」，看不到
   * 其实是换了模型。
   */
  model?: string | null;
  thinkingLevel?: string | null;
  /** 这一轮是否发生了降级（请求的模型没用上）。 */
  modelFallback?: boolean;
  /** 降级前原本要用的模型。 */
  requestedModel?: string | null;
  /**
   * 这一轮开始时 sidecar 是**新建**了会话，而不是接上旧的（issue #537）。
   *
   * 30 分钟空闲后会话被回收，`getOrCreate` 会静默开一个新的 —— 界面上旧消息
   * 还挂着，模型却已经不记得了，接着问就得到莫名其妙的回答。
   */
  restarted?: boolean;
  restoredTurns?: number;
  notices?: ChatNotice[];
}
