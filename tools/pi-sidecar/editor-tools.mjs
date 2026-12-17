import { profileReader } from "./dat-api.mjs";
import { registerQueries } from "./query-tools.mjs";
import { registerBlockTools } from "./block-tools.mjs";
import { registerLedgerTools } from "./ledger-tools.mjs";
import { registerPlanTools } from "./plan-tools.mjs";
import { rejected } from "./tool-results.mjs";

export function buildTools(pi, profileRef, draftOpRef, draftRef) {
  pi.on("tool_call", event => {
    if (!profileRef.signal || profileRef.signal.aborted) return { block: true, reason: "本轮操作已终止" };
    if (!draftRef.permits?.(event.toolName)) return { block: true, reason: "本轮不能使用该工具" };
    if (event.toolName !== "request_operation") return;
    if (!profileRef.value || !draftOpRef.emit || draftRef.requested || !validAction(event.input)) {
      return { block: true, reason: "正式操作需在当前方案中单独申请，由用户确认。此次没有执行。" };
    }
  });

  pi.on("tool_result", event => {
    if (event.details?.ok === false || event.details?.rejected || event.details?.needsProfile) {
      return { isError: true };
    }
  });

  function validAction(input) {
    return input && Object.keys(input).length === 1 && ["generate", "import", "save"].includes(input.action);
  }

  pi.registerTool({
    name: "request_operation",
    label: "请求用户核对",
    description: "用户明确要求生成报告、导入文件、保存编辑时调用，向当前编辑器发一项确认请求。generate 生成、import 导入、save 保存。只请求用户核对，不运行、不写入。用户亲自选文件、确认映射或保存内容。不得声称已经批准、启动或完成。",
    executionMode: "sequential",
    parameters: {
      type: "object", additionalProperties: false, required: ["action"],
      properties: { action: { type: "string", enum: ["generate", "import", "save"] } },
    },
    execute: async (id, params) => {
      if (!validAction(params) || !profileRef.value || draftRef.requested || profileRef.signal?.aborted) {
        return rejected("申请参数或目标无效，本次没有执行。");
      }
      if (!emitOp({ stepId: id, kind: "operation", action: params.action })) {
        return rejected("用户确认入口不可用，未执行任何操作。");
      }
      draftRef.requested = true;
      return {
        content: [{ type: "text", text: "已发送核对请求。等待用户操作，尚未执行。请说明下一步，不能代为确认。" }],
        details: { waitingForUser: true },
      };
    },
  });

  const get = profileReader(profileRef);

  async function currentChapters(profile) {
    const draft = draftRef?.value;
    if (Array.isArray(draft)) return draft;
    const preview = await get(
      `/api/reports/preview?profile=${encodeURIComponent(profile)}&structure=true`
    );
    return preview?.chapters ?? [];
  }

  function emitOp(op) {
    return draftOpRef.emit?.(op) ?? false;
  }

  registerQueries(pi, { profileRef, draftRef, get, currentChapters });
  registerBlockTools(pi, { profileRef, draftRef, get, currentChapters, emitOp });
  registerLedgerTools(pi, { profileRef, draftRef, get, emitOp });
  registerPlanTools(pi, { profileRef, draftRef, emitOp });
}
