import { cardClient, DESIGN_CARD_TOOLS } from "./design-cards.mjs";

const catalog = ["list_modules", "check_metric_plan"];
const readProfile = ["list_metrics", "get_metric_definition", "get_report_structure", "list_reports", "list_report_files"];
const edit = [
  "rename_section", "add_chapter", "add_section", "delete_chapter", "delete_section", "add_block",
  "move_section", "move_block", "duplicate_block", "update_block", "set_metric_short",
  "set_table_columns_short", "set_block_title_short",
  "add_ledger_sheet", "select_ledger_columns", "propose_ledger", "request_operation", "open_report_artifact",
];

export const registeredTools = [...catalog, ...readProfile, ...edit, "preview_profile_plan", "extend_profile_plan", ...DESIGN_CARD_TOOLS];

export function turnPolicy(body, stream) {
  const ctx = body.context ?? {};
  const mode = ctx.planMode;
  const profile = typeof body.profile === "string" ? body.profile.trim() : "";
  if (profile && (/[/\:\x00-\x1f]/.test(profile) || [".", ".."].includes(profile))) throw new Error("方案标识无效");
  if (mode != null && mode !== "new" && mode !== "extend") throw new Error("无法识别设计模式");
  const designing = mode === "new" || mode === "extend";
  const plan = mode === "extend" ? ctx.profilePlan : null;
  if (mode === "extend" && (!plan || typeof plan.name !== "string" ||
      !Array.isArray(plan.chapters) || !Array.isArray(plan.fields))) throw new Error("请重新选择需要补充的待审方案");
  if (ctx.profile && ctx.profile !== profile || designing && ctx.moduleReference) throw new Error("方案与引用模式不匹配");
  const tools = [...catalog];
  if (!ctx.moduleReference) {
    if (!designing && profile) tools.push(...readProfile);
    if (stream) {
      if (designing && cardClient(ctx, stream)) tools.push(...DESIGN_CARD_TOOLS);
      tools.push(plan ? "extend_profile_plan" : "preview_profile_plan");
      if (!designing && profile) {
        tools.push(...edit.filter(name => ctx.shortEdit ? name !== "update_block" : !name.endsWith("_short")));
      }
    }
  }
  const permitted = new Set(tools);
  return { designing, plan, profile: designing || ctx.moduleReference ? null : profile || null,
    tools, permits: name => permitted.has(name) };
}

export const stageLabels = Object.freeze({
  metric: "读取指标定义",
  validate: "核对工作表与列",
  existing: "核对已有台账",
  review: "准备待审建议",
});
