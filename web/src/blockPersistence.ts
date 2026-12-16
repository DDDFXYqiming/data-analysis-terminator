import type { Block } from "./types";

export function savedBlockShape(block: Block): Record<string, unknown> {
  const { type, metric, config, data: _data, sample: _sample, children, ...rest } = block as Block & {
    children?: Block[];
    ratios?: number[];
  };
  const saved: Record<string, unknown> = { ...rest, ...config };
  const nested = children ?? saved.blocks;
  const ratios = saved.ratios;
  for (const key of ["type", "metric", "sample", "data", "children", "blocks", "ratios"]) delete saved[key];
  const out: Record<string, unknown> = { type, ...(metric ? { metric } : {}), ...saved };
  if (type === "row") {
    out.ratios = Array.isArray(ratios) ? ratios : [];
    out.blocks = Array.isArray(nested) ? nested.map(child =>
      child && typeof child === "object" && "config" in child
        ? savedBlockShape(child)
        : { ...(child ?? {}) },
    ) : [];
  }
  return out;
}
