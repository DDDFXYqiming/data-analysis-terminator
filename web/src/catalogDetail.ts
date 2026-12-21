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

// A full-width card can move down a grid row when it opens mid-row.
// Offset that reflow before starting the scroll from the clicked position.
export function expansionScroll(cardTop: number, clickedTop: number, maxScroll: number) {
  // Stay within the 12px grid gap so the previous row stays out of view.
  const target = Math.max(0, Math.round(cardTop - 10));
  return {
    start: restoreScroll(cardTop - clickedTop, Math.max(target, maxScroll)),
    target,
    extra: Math.max(0, target - maxScroll),
  };
}

export function restoreScroll(saved: number, max: number): number {
  if (!Number.isFinite(saved)) return 0;
  return Math.max(0, Math.min(saved, Math.max(0, max)));
}
