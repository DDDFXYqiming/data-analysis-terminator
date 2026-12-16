function norm(value) {
  return String(value ?? "").replace(/\s+/g, "").toLowerCase();
}

function totals(chapters) {
  let blocks = 0;
  let complete = true;
  let sections = 0;
  for (const chapter of chapters) {
    const list = chapter.sections ?? [];
    sections += list.length;
    for (const section of list) {
      if (Array.isArray(section.blocks)) blocks += section.blocks.length;
      else if (Number.isSafeInteger(section.blocks) && section.blocks >= 0) blocks += section.blocks;
      else complete = false;
    }
  }
  return {
    chapters: chapters.length,
    sections,
    ...(complete ? { blocks } : {}),
  };
}

export function queryStructure(chapters, params = {}) {
  if (!Array.isArray(chapters)) return { error: "当前没有可查询的报告结构。" };
  const text = key => typeof params[key] === "string" ? params[key].trim() : "";
  const filters = {
    sectionId: text("sectionId"), sectionTitle: text("sectionTitle"),
    chapterId: text("chapterId"), chapterTitle: text("chapterTitle"),
    blockType: text("blockType"), metric: text("metric"),
  };
  if (params.countsOnly === true) {
    if (Object.values(filters).some(Boolean)) return { error: "countsOnly 只返回未筛选全篇总数，不能和定位条件同用。" };
    return { totals: totals(chapters), countsOnly: true };
  }
  const offset = params.offset == null ? 0 : params.offset;
  const limit = params.limit == null ? 50 : params.limit;
  if (!Number.isInteger(offset) || offset < 0 || offset > 100000) return { error: "offset 必须是非负整数。" };
  if (!Number.isInteger(limit) || limit < 1 || limit > 200) return { error: "limit 必须是 1 到 200 的整数。" };
  const matched = [];
  for (const chapter of chapters) {
    if (filters.chapterId && String(chapter.id) !== filters.chapterId) continue;
    if (filters.chapterTitle && norm(chapter.title) !== norm(filters.chapterTitle)) continue;
    (chapter.sections ?? []).forEach((section, sectionIndex) => {
      if (filters.sectionId && String(section.id) !== filters.sectionId) return;
      if (filters.sectionTitle && norm(section.title) !== norm(filters.sectionTitle)) return;
      const source = Array.isArray(section.blocks) ? section.blocks : [];
      const blockCount = Array.isArray(section.blocks)
        ? section.blocks.length
        : Number.isSafeInteger(section.blocks) && section.blocks >= 0 ? section.blocks : null;
      const allBlocks = source.map((block, index) => ({ block, index }));
      const wantsBlocks = Boolean(filters.sectionId || filters.sectionTitle || filters.blockType || filters.metric);
      const picked = filters.blockType || filters.metric
        ? allBlocks.filter(({ block }) => (!filters.blockType || block.type === filters.blockType)
          && (!filters.metric || String(block.metric ?? "") === filters.metric))
        : allBlocks;
      const blocks = wantsBlocks ? picked.map(({ block, index }) => ({ ...block, no: block.no ?? index + 1 })) : [];
      if ((filters.blockType || filters.metric) && !blocks.length) return;
      matched.push({
        chapter: { id: String(chapter.id), title: chapter.title ?? "" },
        section: {
          id: String(section.id), title: section.title ?? "", renderer: section.renderer ?? null,
          position: sectionIndex + 1, blockCount, storedBlocks: Array.isArray(section.blocks),
        },
        blocks, includeAllBlocks: Boolean(filters.sectionId || filters.sectionTitle) && !filters.blockType && !filters.metric,
      });
    });
  }
  const selected = matched.slice(offset, offset + limit);
  return {
    totals: totals(chapters), matched: matched.length, offset, end: offset + selected.length,
    hasMore: offset + selected.length < matched.length, items: selected,
  };
}
