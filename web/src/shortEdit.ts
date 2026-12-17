import type { Block, Chapter } from "./types";

export type ShortMetric = {
  id: string;
  module?: string;
  title?: string;
  field?: string;
};

export type ShortEditBinding = {
  version: 1;
  profile: string;
  draftId: string;
  draftFingerprint: string;
  selected: string | null;
  blocks: Array<{
    ref: string;
    sectionId: string;
    sectionTitle: string;
    blockIndex: number;
    blockIdentity: string;
    blockType: string;
    metric: string;
    title: string;
    fieldFingerprint: string;
    columns: Array<{
      ref: string;
      key: string;
      label: string;
      numeric: boolean;
      value: Record<string, unknown>;
    }>;
  }>;
  metrics: Array<{
    ref: string;
    id: string;
    label: string;
  }>;
};

function hash(value: unknown) {
  const text = JSON.stringify(value) ?? "null";
  let out = 2166136261;
  for (let i = 0; i < text.length; i += 1) {
    out ^= text.charCodeAt(i);
    out = Math.imul(out, 16777619);
  }
  return (out >>> 0).toString(36);
}

function columnValue(value: unknown) {
  if (!value || typeof value !== "object" || Array.isArray(value)) return {};
  return value as Record<string, unknown>;
}

export function shortEditPrompt(binding: ShortEditBinding) {
  const selected = binding.blocks.find(item => item.ref === binding.selected);
  const lines = [
    "本轮短参数：工具只接受下列 b/m/c 引用，不得改写为真实 id，也不得传其他配置键。",
    ...binding.blocks.map(item => {
      const shape = item.blockType === "table" ? "表格" : item.blockType === "chart" ? "图表" : item.blockType;
      return `${item.ref} = 「${item.sectionTitle}」第 ${item.blockIndex} 块${item.title ? `「${item.title}」` : ""}（${shape}）`;
    }),
    `可换指标：${binding.metrics.map(item => `${item.ref} = ${item.label}`).join("；") || "（无）"}`,
  ];
  if (selected?.columns.length) {
    lines.push(`b${selected.ref.slice(1)} 的现有列：${selected.columns.map(item => `${item.ref} = ${item.label}`).join("；")}`);
    lines.push("改表格列时把要保留的 c 引用按目标顺序传入，不能重复或引用其他块的列。");
  }
  return lines.join("\n");
}

export function makeShortEdit(
  profile: string,
  draftId: string,
  chapters: Chapter[],
  metrics: ShortMetric[],
  identity: (block: Block) => string,
  selected: { sectionId: string; idx: number; identity?: string } | null,
): ShortEditBinding {
  const blocks: ShortEditBinding["blocks"] = [];
  for (const chapter of chapters) {
    for (const section of chapter.sections ?? []) {
      (section.blocks ?? []).forEach((block, index) => {
        const config = columnValue(block.config);
        const rawColumns = Array.isArray(config.columns) ? config.columns : [];
        blocks.push({
          ref: `b${blocks.length + 1}`,
          sectionId: String(section.id),
          sectionTitle: String(section.title || "未命名小节"),
          blockIndex: index + 1,
          blockIdentity: identity(block),
          blockType: String(block.type || "block"),
          metric: String(block.metric || ""),
          title: String(config.title || ""),
          fieldFingerprint: hash({ type: block.type, metric: block.metric, config }),
          columns: rawColumns.map((value, columnIndex) => {
            const item = columnValue(value);
            const key = String(item.key ?? "");
            return {
              ref: `c${columnIndex + 1}`,
              key,
              label: String(item.label ?? key),
              numeric: item.numeric === true,
              value: item,
            };
          }),
        });
      });
    }
  }
  const selectedRef = selected
    ? blocks.find(item => item.sectionId === selected.sectionId && item.blockIndex === selected.idx + 1 &&
      (selected.identity === undefined || selected.identity === item.blockIdentity))?.ref ?? null
    : null;
  return {
    version: 1,
    profile,
    draftId,
    draftFingerprint: hash(chapters),
    selected: selectedRef,
    blocks,
    metrics: metrics.map((metric, index) => ({
      ref: `m${index + 1}`,
      id: metric.id,
      label: [metric.title, metric.field].filter(Boolean).join(" · ") || metric.id,
    })),
  };
}
