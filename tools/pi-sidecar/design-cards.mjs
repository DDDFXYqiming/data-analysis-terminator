import { createHash, randomUUID } from "node:crypto";
import { rejected } from "./tool-results.mjs";

export const DESIGN_CARD_EVENT = "dat:design-card:v1";
export const DESIGN_CARD_TOOLS = ["read_design_guide", "ask_design_question"];
const id = /^[a-f0-9]{32}$/;
const moduleId = /^[a-z][a-z0-9_]{0,119}$/;
const ttl = 10 * 60_000;
const displayText = (value, limit) => typeof value === "string"
  ? [...value.replace(/[\p{Cc}\p{Cf}]/gu, " ").trim()].slice(0, limit).join("")
  : "";
const makeId = () => randomUUID().replaceAll("-", "");
const answerText = (card, option) => `${card.title}：${option.label}`;

export function cardClient(context, stream) {
  const surface = context?.uiCards;
  return stream && surface?.v === 1 && id.test(surface.scope ?? "") && id.test(context?.controlId ?? "")
    ? { scope: surface.scope, turnId: context.controlId } : null;
}

function stable(value) {
  return JSON.stringify(value, (_key, child) => child && typeof child === "object" && !Array.isArray(child)
    ? Object.fromEntries(Object.keys(child).sort().map(key => [key, child[key]])) : child);
}

export function cardBinding(conversation, profile, mode, plan, client) {
  if (!client) return "";
  return createHash("sha256").update(stable([conversation, profile, mode, plan, client.scope])).digest("hex");
}

// A bounded, ephemeral binding per real Pi session. Never serialized into chat history.
export function createDesignCards(now = Date.now) {
  let outstanding = null;
  return {
    consume(answer, text, binding) {
      if (answer == null) {
        outstanding = null; // an explicit free-text reply supersedes the last question
        return true;
      }
      const card = outstanding;
      if (!card || now() >= card.expiresAt || card.binding !== binding ||
          answer.cardId !== card.cardId || answer.turnId !== card.turnId || !id.test(answer.optionId ?? "")) return false;
      const option = card.options.find(o => o.id === answer.optionId);
      if (!option || text !== answerText(card, option)) return false;
      outstanding = null; // replay cannot re-confirm
      return true;
    },
    begin(client, binding, designing, emit) {
      if (!client) return null;
      let modulePages = 0, questionIssued = false;
      return ({kind, stepId, value}) => {
        if (!value || typeof value !== "object" || !/^[\w.:-]{1,128}$/.test(stepId ?? "")) return false;
        const base = { v: 1, revision: 1, ...client, cardId: makeId(), stepId, expiresAt: now() + ttl };
        if (kind === "modules" && modulePages < 2) {
          const modules = (value.items ?? []).slice(0, 32).filter(row => moduleId.test(row.name ?? "")).map(row => ({
            name: row.name,
            label: displayText(row.label || row.title || row.name, 100),
            description: displayText(row.description, 240),
            params: (Array.isArray(row.params) ? row.params : []).slice(0, 12)
              .map(param => displayText(param?.label || param?.key || param?.name || param, 64)).filter(Boolean),
          }));
          const didEmit = emit({ ...base, kind, modules, title: "本轮查询的模块", fallback: "目录不可交互时，可用模块库查找，或直接在对话中说明要用的模块。",
            matched: Math.max(modules.length, Math.min(9999, Number(value.matched) || 0)), returned: modules.length,
            hasMore: Boolean(value.hasMore || value.items?.length > modules.length) });
          if (didEmit) modulePages++;
          return didEmit;
        }
        if (kind === "choice" && designing && !questionIssued) {
          const title = displayText(value.title, 160);
          const options = [...new Set((Array.isArray(value.options) ? value.options : []).map(s => displayText(s, 110)).filter(Boolean))];
          if (!title || options.length < 2 || options.length > 5) return false;
          const card = { ...base, kind, title, options: options.map(label => ({ id: makeId(), label })),
            fallback: `${title} 可以直接写出你的口径；还不确定也可以先不选。` };
          if (!emit(card)) return false;
          outstanding = { ...card, binding };
          questionIssued = true;
          return true;
        }
        return false;
      };
    },
    discard(turnId) { if (outstanding?.turnId === turnId) outstanding = null; },
  };
}

const GUIDE = [
  "DAT 建档流程 v1（项目内置，只读）：缺统计期间、日期字段或去重对象会改变结果时，先集中追问，不默认口径。",
  "用 list_modules 读真实候选，精确模块名再查参数与输入形状；模块不是指标实例。缺模块或字段就说明，不造指标或数据。",
  "新建先设计字段/章节/指标并校验。续写以当前手改稿为准，只补新增项，已命名字段和指标按现有标识复用。",
  "每轮最多送审一份方案。只有用户亲自在待审界面确认才创建；不用报告运行验证草稿，也不声称已执行正式操作。",
].join("\n");

export function registerDesignCardTools(pi, draftRef) {
  pi.registerTool({
    name: "read_design_guide", label: "读建档内置说明", executionMode: "parallel",
    description: "仅建档或手改续写按需读固定的 DAT 建档流程，不能读文件或安装技能。",
    parameters: { type: "object", additionalProperties: false, required: ["id"], properties: { id: { type: "string", enum: ["dat-profile-design-v1"] } } },
    execute: async (_stepId, input) => input?.id === "dat-profile-design-v1"
      ? { content: [{ type: "text", text: GUIDE }], details: { ok: true, version: 1 } }
      : rejected("只支持登记的 DAT 建档说明，不支持路径、外部技能或文件。"),
  });
  pi.registerTool({
    name: "ask_design_question", label: "请用户核对统计口径", executionMode: "sequential",
    description: "仅在明确建档或续写、存在会改变数据口径的歧义时集中追问。给一个问题和 2–5 个人能懂的选项，不默认选择；用户发送答案前不要送审。",
    parameters: { type: "object", additionalProperties: false, required: ["title", "options"], properties: {
      title: { type: "string", maxLength: 160 },
      options: { type: "array", minItems: 2, maxItems: 5, items: { type: "string", maxLength: 110 } },
    } },
    execute: async (stepId, input) => {
      if (draftRef.sent || !draftRef.cardTurn?.enabled) return rejected("不能在此轮发送卡片，请用普通文字追问。");
      const event = { kind: "choice", stepId, value: input, accepted: false };
      pi.events.emit(DESIGN_CARD_EVENT, event);
      if (!event.accepted) return rejected("未发送口径卡，使用文字追问即可。");
      draftRef.cardTurn.questionAsked = true;
      return { content: [{ type: "text", text: "已显示口径选项，尚未收到用户回答。可以直接用文字回复；不要假定选项已确认。" }], details: { ok: true } };
    },
  });
}
