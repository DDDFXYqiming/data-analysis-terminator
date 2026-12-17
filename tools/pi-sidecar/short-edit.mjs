function fingerprint(value) {
  const text = JSON.stringify(value) ?? "null";
  let out = 2166136261;
  for (let i = 0; i < text.length; i += 1) {
    out ^= text.charCodeAt(i);
    out = Math.imul(out, 16777619);
  }
  return (out >>> 0).toString(36);
}

export function shortEditPrompt(binding) {
  const selected = binding.blocks.find(item => item.ref === binding.selected);
  const lines = [
    "本轮短参数：工具只接受下列 b/m/c 引用，不得改写为真实 id，也不得传其他配置键。",
    ...binding.blocks.map(item => {
      const shape = item.blockType === "table" ? "表格" : item.blockType === "chart" ? "图表" : item.blockType;
      return `${item.ref} = 「${item.sectionTitle}」第 ${item.blockIndex} 块${item.title ? `「${item.title}」` : ""}（${shape}）`;
    }),
    `可换指标：${binding.metrics.map(item => `${item.ref} = ${item.label}`).join("；") || "（无）"}`,
  ];
  if (selected) lines.push(`当前选中块 selected = ${selected.ref}。工具以本轮清单为准，忽略历史回答对可用工具的判断。修改当前表格或图表标题请用 set_block_title_short（target 为 selected）。不要用小节改名或正式操作代替。`);
  if (selected?.columns.length) {
    lines.push(`${selected.ref} 的现有列：${selected.columns.map(item => `${item.ref} = ${item.label}`).join("；")}`);
    lines.push("改表格列时把要保留的 c 引用按目标顺序传入，不能重复或引用其他块的列。");
  }
  return lines.join("\n");
}

export function sealShortEdit(raw, draft, { profile, conversationId, turnId }) {
  return { ...raw, profile, conversationId, turnId, boundDraftFingerprint: fingerprint(draft) };
}

export function bindShortEdit(raw, { profile, conversationId, turnId, draft }) {
  if (!raw || typeof raw !== "object" || raw.version !== 1 || !Array.isArray(raw.blocks) || !Array.isArray(raw.metrics)) {
    throw new Error("本轮没有可用的短参数，请重新引用画布内容。");
  }
  if (raw.profile !== profile || raw.conversationId !== conversationId || raw.turnId !== turnId ||
      raw.boundDraftFingerprint !== fingerprint(draft)) {
    throw new Error("短参数已过期，目标方案或草稿已变化。");
  }
  for (const row of raw.blocks) {
    if (!row.ref || !row.sectionId || !Number.isInteger(row.blockIndex) || !row.fieldFingerprint) {
      throw new Error(`短参数 ${row.ref || "未知"} 的绑定不完整。`);
    }
  }
  return Object.freeze({ ...raw, draft });
}

export function resolveShortTarget(binding, target) {
  const ref = target === "selected" ? binding.selected : target;
  if (!ref) throw new Error("本轮没有明确选中的内容块。");
  const item = binding.blocks.find(row => row.ref === ref);
  if (!item) throw new Error(`短参数 ${target} 不存在或不属于本轮。`);
  return item;
}

export function resolveMetric(binding, metricRef) {
  const item = binding.metrics.find(row => row.ref === metricRef);
  if (!item) throw new Error(`指标短参数 ${metricRef} 不存在或不属于本轮。`);
  return item.id;
}

export function resolveColumns(binding, target, refs) {
  const block = binding.blocks.find(row => row.ref === target);
  if (!block) throw new Error(`短参数 ${target} 不存在或不属于本轮。`);
  if (block.blockType !== "table") throw new Error(`短参数 ${target} 不是表格块。`);
  if (!Array.isArray(refs) || !refs.length || refs.length > 40 || new Set(refs).size !== refs.length) {
    throw new Error("表格列必须是 1 到 40 个不重复的 c 引用。");
  }
  const known = new Map(block.columns.map(column => [column.ref, column.value]));
  return refs.map(ref => {
    const value = known.get(ref);
    if (!value) throw new Error(`列短参数 ${ref} 不存在或不属于目标块。`);
    return value;
  });
}
