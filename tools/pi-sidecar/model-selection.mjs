import { InMemoryCredentialStore } from "@earendil-works/pi-ai";
import { ModelRuntime } from "@earendil-works/pi-coding-agent";

export const MODEL_SELECTION_PROTOCOL = 3;
export class ModelSelectionError extends Error {}

export const DEFAULT_CONTEXT_WINDOW = 500000;

export function compactionBudget(window) {
  return { enabled: true, reserveTokens: Math.min(16384, Math.floor(window / 4)),
    keepRecentTokens: Math.min(20000, Math.floor(window / 3)) };
}

const protocols = new Map([
  ["openai-chat", "openai-completions"],
  ["openai-responses", "openai-responses"],
  ["anthropic-messages", "anthropic-messages"],
]);

export function resolveModel(body) {
  const key = typeof body.model === "string" ? body.model.trim() : "";
  const api = protocols.get(body.protocol);
  if (!key || !api || typeof body.modelToken !== "string" || !/^[A-Za-z0-9_-]{43}$/.test(body.modelToken)) {
    throw new ModelSelectionError("缺少本轮模型配置，请检查系统配置中的模型服务。没有改用其他模型。");
  }
  const contextWindow = body.contextWindow ?? DEFAULT_CONTEXT_WINDOW;
  if (!Number.isInteger(contextWindow) || contextWindow < 8192 || contextWindow > 2000000) {
    throw new ModelSelectionError("对话上下文上限无效。请在系统配置填写服务商支持的 token 上限。");
  }
  return { key, api, token: body.modelToken, contextWindow, imageInput: body.imageInput === true };
}

export async function createModelRuntime(resolved, apiBase) {
  const runtime = await ModelRuntime.create({
    credentials: new InMemoryCredentialStore(), modelsPath: null, refreshOnCreate: false,
  });
  const provider = "dat";
  const baseUrl = apiBase.replace(/\/+$/, "") + "/internal/model" + (resolved.api === "anthropic-messages" ? "" : "/v1");
  runtime.registerProvider(provider, {
    baseUrl,
    api: resolved.api,
    models: [{
      id: resolved.key, name: resolved.key, input: resolved.imageInput ? ["text", "image"] : ["text"], reasoning: true,
      contextWindow: resolved.contextWindow, maxTokens: Math.min(8192, Math.floor(resolved.contextWindow / 4)),
      cost: { input: 0, output: 0, cacheRead: 0, cacheWrite: 0 },
      ...(resolved.api === "openai-completions" ? { compat: {
        supportsDeveloperRole: false, supportsStore: false, supportsStrictMode: false, supportsUsageInStreaming: false,
      } } : {}),
    }],
  });
  await runtime.setRuntimeApiKey(provider, resolved.token);
  const model = runtime.getModel(provider, resolved.key);
  if (!model) throw new ModelSelectionError("无法使用所选模型。请到系统配置查看可用模型，没有改用其他模型。");
  return { runtime, model };
}

export async function checkModel(body, apiBase) {
  const resolved = resolveModel(body);
  const { runtime, model } = await createModelRuntime(resolved, apiBase);
  const result = await runtime.completeSimple(model, {
    messages: [{ role: "user", content: "连接测试。请仅回复正常，无需调用工具。", timestamp: Date.now() }],
    tools: [{ name: "check_connection", description: "确认连接", parameters: { type: "object", properties: {} } }],
  }, {
    signal: AbortSignal.timeout(15000), maxRetries: 0,
    reasoning: body.thinkingLevel || undefined,
  });
  if (result.stopReason === "error" || result.stopReason === "aborted" ||
      !result.content.some(c => (c.type === "text" && c.text.trim()) || c.type === "toolCall")) {
    throw new ModelSelectionError("AI 对话未收到有效回复，请检查流式输出、工具调用支持和服务连接。");
  }
  return { model: model.id };
}
