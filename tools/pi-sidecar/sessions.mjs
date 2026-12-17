import { agentDir } from "./isolation.mjs";
import { API_BASE } from "./dat-api.mjs";
import { registeredTools } from "./turn-policy.mjs";
import { createModelRuntime, compactionBudget } from "./model-selection.mjs";
import { registerContext } from "./turn-context.mjs";
import { buildTools } from "./editor-tools.mjs";
import { createDesignCards, registerDesignCardTools } from "./design-cards.mjs";
import {
  createAgentSession,
  createEventBus,
  DefaultResourceLoader,
  SettingsManager,
  SessionManager,
} from "@earendil-works/pi-coding-agent";

const SESSION_TTL_MS = Number(process.env.PI_SIDECAR_TTL || 30 * 60 * 1000);
const revived = new Set();
const sessions = new Map();

export function sessionStatus() {
  return { sessions: sessions.size, models: [...sessions.values()].map(e => e.modelKey).filter(Boolean) };
}

export function activeSession(conversationId) {
  return sessions.get(conversationId);
}

function restoreConversation(history, model) {
  const manager = SessionManager.inMemory(agentDir);
  const timestamp = Date.now();
  let restored = 0;
  for (const item of Array.isArray(history) ? history.slice(-32) : []) {
    if (typeof item?.user !== "string" || typeof item?.assistant !== "string") continue;
    manager.appendMessage({ role: "user", content: item.user, timestamp });
    manager.appendMessage({
      role: "assistant", content: [{ type: "text", text: item.assistant }],
      api: model.api, provider: model.provider, model: model.id, stopReason: "stop", timestamp,
      usage: { input: 0, output: 0, cacheRead: 0, cacheWrite: 0, totalTokens: 0,
        cost: { input: 0, output: 0, cacheRead: 0, cacheWrite: 0, total: 0 } },
    });
    restored++;
  }
  if (restored) console.info("[pi-sidecar] restored turns:", restored);
  return { manager, restored };
}

async function createSession(conversationId, resolved, thinkingLevel, modelRuntime, model, history) {
  const profileRef = { value: null, signal: null };
  const draftRef = {
    value: null, turnContext: "", decisions: new Map(),
    shortEdit: null, conversationId: "", turnId: "",
    ledger: null,
  };
  const draftOpRef = { emit: null };

  const cardBus = createEventBus();
  const designCards = createDesignCards();
  const settingsManager = SettingsManager.inMemory({ compaction: compactionBudget(resolved.contextWindow) });
  const resourceLoader = new DefaultResourceLoader({
    cwd: agentDir,
    agentDir,
    settingsManager,
    noThemes: true,
    systemPrompt: "",
    appendSystemPrompt: [],
    noExtensions: true,
    noSkills: true,
    noPromptTemplates: true,
    noContextFiles: true,
    eventBus: cardBus,
    extensionFactories: [(pi) => {
      registerContext(pi, draftRef);
      buildTools(pi, profileRef, draftOpRef, draftRef);
      registerDesignCardTools(pi, draftRef);
    }],
  });
  await resourceLoader.reload();

  const allowedTools = registeredTools;
  const { manager, restored } = restoreConversation(history, model);
  const { session } = await createAgentSession({
    cwd: agentDir,
    agentDir,
    settingsManager,
    thinkingLevel: "off",
    modelRuntime,
    model,
    sessionManager: manager,
    resourceLoader,
    tools: allowedTools,
  });
  const defaultThinking = session.thinkingLevel;
  if (thinkingLevel) session.setThinkingLevel(thinkingLevel, { persist: false });
  const active = session.getActiveToolNames();
  if (active.length !== allowedTools.length || allowedTools.some((name) => !active.includes(name))) {
    session.dispose();
    throw new Error("Pi 工具清单与编辑器配置不一致，已停止本次对话");
  }
  console.info("[pi-sidecar] active tools:", active.join(","));

  const entry = {
    allowedTools, restored, cardBus, designCards,
    session,
    profileRef,
    draftOpRef,
    draftRef,
    lastUsed: Date.now(),
    conversationId,
    modelKey: resolved.key,
    api: resolved.api,
    contextWindow: resolved.contextWindow,
    imageInput: resolved.imageInput,
    modelRuntime,
    defaultThinking,
    requestedThinking: thinkingLevel,
    thinkingLevel: thinkingLevel ? session.thinkingLevel : null,
  };
  return entry;
}

export function discard(entry, cancel = false) {
  const { session, conversationId } = entry;
  if (sessions.get(conversationId) === entry) sessions.delete(conversationId);
  if (cancel) {
    return (async () => {
      try {
        await session.abort();
      } catch {
      }
      try {
        await session.waitForIdle?.();
      } catch {
      }
      try {
        await session.dispose();
      } catch {
      }
    })();
  }
  try {
    Promise.resolve(session.dispose()).catch(() => {});
  } catch {
  }
  return Promise.resolve();
}

export async function getOrCreate(conversationId, resolved, thinkingLevel, signal, scope, history) {
  const existing = sessions.get(conversationId);
  if (existing && existing.scope === scope && existing.modelKey === resolved.key && existing.api === resolved.api &&
      existing.contextWindow === resolved.contextWindow && existing.imageInput === resolved.imageInput) {
    await existing.modelRuntime.setRuntimeApiKey("dat", resolved.token);
    signal.throwIfAborted();
    if (existing.requestedThinking !== thinkingLevel) {
      existing.session.setThinkingLevel(thinkingLevel ?? existing.defaultThinking, { persist: false });
      existing.requestedThinking = thinkingLevel;
      existing.thinkingLevel = thinkingLevel ? existing.session.thinkingLevel : null;
    }
    existing.lastUsed = Date.now();
    revived.delete(conversationId);
    existing.restarted = false;
    existing.restored = 0;
    return existing;
  }
  if (existing) discard(existing);
  const { runtime, model } = await createModelRuntime(resolved, API_BASE);
  signal.throwIfAborted();
  const entry = await createSession(conversationId, resolved, thinkingLevel, runtime, model, history);
  entry.scope = scope;
  if (signal.aborted) {
    discard(entry);
    throw signal.reason;
  }
  sessions.set(conversationId, entry);
  entry.restarted = revived.has(conversationId) && !entry.restored;
  if (entry.restored) revived.delete(conversationId);
  return entry;
}

export function expireSessions(busy) {
  const now = Date.now();
  for (const [id, entry] of sessions) {
    if (!busy.has(id) && now - entry.lastUsed > SESSION_TTL_MS) {
      discard(entry);
      revived.add(id);
    }
  }
}
