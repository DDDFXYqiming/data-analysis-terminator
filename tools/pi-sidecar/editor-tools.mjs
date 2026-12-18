import { registerDesignCardTools } from "./design-cards.mjs";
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
    if (!input || !Object.hasOwn(input, "action")) return false;
    const keys = Object.keys(input);
    if (["generate", "import", "save"].includes(input.action)) return keys.length === 1;
    if (input.action === "rename-profile") return keys.length === 2 && typeof input.title === "string"
      && Boolean(input.title.trim()) && input.title.trim().length <= 50;
    return input.action === "edit-field" && keys.length === 4 && ["rename", "type", "alias"].includes(input.change)
      && typeof input.field === "string" && Boolean(input.field.trim()) && input.field.trim().length <= 128
      && typeof input.value === "string" && input.value.length <= 128;
  }

  pi.registerTool({
    name: "request_operation",
    label: "请求用户核对",
    description: "用户明确要求生成报告、导入文件、保存编辑或修改当前档案时，向当前编辑器发一项核对请求。generate 生成，import 导入，save 保存，rename-profile 改显示名（给 title），edit-field 修改当前档案中一个已有字段（给 field、change、value；change 是 rename 改名、type 改类型、alias 改来源表头）。缺确切字段或新值就追问，不猜。只请求用户确认，不能代为批准、启动、完成或写文件。",
    executionMode: "sequential",
    parameters: {
      type: "object", additionalProperties: false, required: ["action"],
      properties: {
        action: { type: "string", enum: ["generate", "import", "save", "rename-profile", "edit-field"] },
        title: { type: "string", maxLength: 50 }, field: { type: "string", maxLength: 128 },
        change: { type: "string", enum: ["rename", "type", "alias"] }, value: { type: "string", maxLength: 128 },
      },
    },
    execute: async (id, params) => {
      if (!validAction(params) || !profileRef.value || draftRef.requested || profileRef.signal?.aborted) {
        return rejected("申请参数或目标无效，本次没有执行。");
      }
      const operation = params.action === "rename-profile" ? { kind: "formalProfile", change: { kind: params.action, title: params.title.trim() } }
        : params.action === "edit-field" ? { kind: "formalProfile", change: {
          kind: params.action, field: params.field.trim(), change: params.change, value: params.value.trim(),
        } } : { kind: "operation", action: params.action };
      if (!emitOp({ stepId: id, ...operation })) {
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
  pi.registerTool({
    name: "open_report_artifact",
    label: "定位并打开成品",
    executionMode: "sequential",
    description: "用户要求打开指定成品时，先从 list_reports 选择当前方案的准确归档标识，再用此工具给出格式；同格式多份时用 list_report_files 核对文件名。只准备页面上的打开入口，不生成或读取正文，不得说已经读过。不要使用文件路径或猜归档标识。其他方案需要先切换方案。",
    parameters: {
      type: "object", additionalProperties: false, required: ["archive", "format"],
      properties: { archive: { type: "string", maxLength: 160 },
        format: { type: "string", enum: ["html", "markdown", "docx", "xlsx"] },
        filename: { type: "string", maxLength: 240 } },
    },
    execute: async (id, params) => {
      const validName = value => typeof value === "string" && value.trim() === value && Boolean(value)
        && !/[\\/:\x00-\x1f]/.test(value) && ![".", ".."].includes(value);
      if (!profileRef.value || !draftOpRef.emit || !profileRef.signal || profileRef.signal.aborted
          || !validName(params?.archive) || !["html", "markdown", "docx", "xlsx"].includes(params?.format)
          || params.filename !== undefined && !validName(params.filename)) {
        return rejected("需要当前方案的精确归档标识、格式和可选文件名；没有打开或读取正文。");
      }
      const query = new URLSearchParams({archive: params.archive, kind: params.format});
      if (params.filename) query.set("filename", params.filename);
      let selection;
      try {
        selection = await get(`/api/profiles/${encodeURIComponent(profileRef.value)}/archive-selection?${query}`);
      } catch {
        return rejected("这个方案和版本的成品未核对成功。请从历史成品核对归档份次；若相同格式有多份，请指定文件名。没有读取正文。");
      }
      if (selection?.profile !== profileRef.value || !emitOp({ stepId: id, kind: "archiveSelection", selection })) {
        return rejected("当前页面已切换或不可用，未打开或读取成品。");
      }
      return { content: [{type: "text", text: "已为当前方案准备准确的成品打开入口。用户点开后可查看，未读取正文。"}],
        details: {ok: true, waitingForUser: true} };
    },
  });
  registerBlockTools(pi, { profileRef, draftRef, get, currentChapters, emitOp });
  registerLedgerTools(pi, { profileRef, draftRef, get, emitOp });
  registerPlanTools(pi, { profileRef, draftRef, emitOp });
  registerDesignCardTools(pi, draftRef);
}
