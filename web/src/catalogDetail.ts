import type { ModuleSchema } from "./types";

/**
 * 模块库展开态用的小计算（纯函数，方便做行为测试）。
 * #173：参数与依赖折叠行的摘要、输出字段一句话、展开时的最小滚动量。
 */

function isRequired(p: { key: string; required?: boolean }) {
  return p.key === "field" || !!p.required;
}

/** 折叠行右侧的摘要：必填项计数、参数个数、是否需要上游结果。 */
export function depsMeta(schema: ModuleSchema): string {
  const params = schema.params ?? [];
  const required = params.filter(isRequired).length;
  const parts: string[] = [];
  if (required) parts.push(`${required} 项必填`);
  if (params.length) parts.push(`${params.length} 个参数`);
  else parts.push("无需参数");
  if ((schema.upstream_inputs ?? []).length) parts.push("需上游结果");
  return parts.join(" · ");
}

/** 输出字段的一句话：动态 / 已声明 / 未声明。 */
export function outputSummary(schema: ModuleSchema): string {
  if (schema.output_shape === "dynamic") return "随参数变化（未声明固定字段）";
  const fields = schema.output_fields ?? [];
  return fields.length ? fields.join("、") : "未声明";
}

/**
 * 展开卡片后，为了让「标题 + 首段用途」留在视口里，滚动容器要挪多少像素。
 *
 * - 标题已被滚到视口上方：只往回拉到标题贴顶（负值），不做整页跳顶。
 * - 用途段落在视口下方：向下挪到用途可见为止，最多挪到标题贴顶。
 * - 其余情况：0，不动。
 */
export function expandScrollDelta(box: {
  headTop: number;
  purposeBottom: number;
  /** 首屏引导区（用途 + 可用操作 + 输出示意）的底边；缺省只保证用途可见 */
  revealBottom?: number;
  viewTop: number;
  viewBottom: number;
}): number {
  const margin = 8;
  const { headTop, purposeBottom, viewTop, viewBottom } = box;
  if (headTop < viewTop) return Math.min(0, headTop - viewTop - margin);
  const target = Math.max(purposeBottom, box.revealBottom ?? purposeBottom);
  const overflow = target - (viewBottom - margin);
  if (overflow <= 0) return 0;
  // 最多让标题贴到视口顶，不做整页跳顶
  const room = Math.max(0, headTop - viewTop - margin);
  return Math.min(overflow, room);
}

/** 收起时还原浏览位置：按列表原来的滚动量滚动，并夹在可滚范围内。 */
export function restoreScroll(saved: number, max: number): number {
  if (!Number.isFinite(saved)) return 0;
  return Math.max(0, Math.min(saved, Math.max(0, max)));
}
