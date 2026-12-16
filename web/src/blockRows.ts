import { savedBlockShape } from "./blockPersistence";
import { patchBlock } from "./selection";
import type { Block } from "./types";

export type Placement = "before" | "after" | "left" | "right" | number;

export function rowChildrenOf(row: Block): Block[] {
  const children = Array.isArray(row.config.blocks) ? row.config.blocks : [];
  const values = Array.isArray(row.data?.children) ? row.data.children : [];
  return children.map((raw, i) => {
    const { type = "text", metric = "", data: _data, sample, ...config } = raw ?? {};
    const value = values[i];
    return {
      type, metric, config, data: value?.data ?? null,
      ...(sample || (value?.sample ?? row.sample) ? { sample: true } : {}),
    };
  });
}

export function rowRatios(row: Block, count: number): number[] {
  const ratios = row.config.ratios;
  return Array.isArray(ratios) && ratios.length === count
    ? ratios.map(value => Math.max(.1, Number(value) || 1))
    : Array(count).fill(1);
}

export function packRow(row: Block, children: Block[], ratios: number[]): Block {
  if (children.length === 1) return patchBlock(row, children[0]);
  const config = { ...(row.type === "row" ? row.config : {}), ratios, blocks: children.map(savedBlockShape) };
  const data = { children: children.map(b => ({ data: b.data, sample: !!b.sample })) };
  const patch = { config, data, sample: children.some(b => b.sample) };
  return patchBlock(row, { ...patch, type: "row", metric: "" });
}

export function placeBlock(list: Block[], from: number, to: number, position: Placement, child?: number) {
  const source = list[from];
  const target = list[to];
  if (!source || !target || (from === to && child === undefined)) return;
  const next = list.slice();
  let moved = source;
  let weight = 1;
  let at = to;
  const alone = position === "before" || position === "after";
  if (child !== undefined) {
    const parts = rowChildrenOf(source);
    if (parts.length < 2 || !parts[child]) return;
    const widths = rowRatios(source, parts.length);
    [moved] = parts.splice(child, 1);
    [weight] = widths.splice(child, 1);
    if (from !== to || alone) next[from] = packRow(source, parts, widths);
  } else {
    next.splice(from, 1);
    if (from < to) at--;
  }
  if (alone) {
    if (position === "after") at++;
    if (at === from && child === undefined) return;
    next.splice(at, 0, moved);
  } else {
    if (moved.type === "row") return;
    const parts = target.type === "row" ? rowChildrenOf(target) : [target];
    if (!parts.length) return;
    const widths = rowRatios(target, parts.length);
    let slot = position === "left" ? 0 : position === "right" ? parts.length : position;
    if (!Number.isInteger(slot) || slot < 0 || slot > parts.length) return;
    if (from === to && child !== undefined) {
      parts.splice(child, 1);
      widths.splice(child, 1);
      if (child < slot) slot--;
      if (child === slot) return;
    } else {
      weight = widths.reduce((sum, w) => sum + w, 0) / widths.length;
    }
    parts.splice(slot, 0, moved);
    widths.splice(slot, 0, weight);
    next[at] = packRow(target, parts, widths);
  }
  return { next, at };
}
