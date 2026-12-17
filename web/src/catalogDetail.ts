import type { ModuleSchema } from "./types";


function isRequired(p: { key: string; required?: boolean }) {
  return p.key === "field" || !!p.required;
}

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

export function outputSummary(schema: ModuleSchema): string {
  if (schema.output_shape === "dynamic") return "随参数变化（未声明固定字段）";
  const fields = schema.output_fields ?? [];
  return fields.length ? fields.join("、") : "未声明";
}

export function expandScrollDelta(box: {
  headTop: number;
  purposeBottom: number;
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
  const room = Math.max(0, headTop - viewTop - margin);
  return Math.min(overflow, room);
}

export function restoreScroll(saved: number, max: number): number {
  if (!Number.isFinite(saved)) return 0;
  return Math.max(0, Math.min(saved, Math.max(0, max)));
}
