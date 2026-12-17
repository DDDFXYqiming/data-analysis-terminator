function norm(value) {
  return String(value ?? "").replace(/\s+/g, "").toLowerCase();
}

export function structureTotals(chapters) {
  let blocks = 0;
  let complete = true;
  let sections = 0;
  for (const chapter of chapters) {
    const list = chapter?.sections ?? [];
    sections += list.length;
    for (const section of list) {
      const count = blockCount(section);
      if (count == null) complete = false;
      else blocks += count;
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
    return { totals: structureTotals(chapters), countsOnly: true };
  }
  const offset = params.offset == null ? 0 : params.offset;
  const limit = params.limit == null ? 50 : params.limit;
  if (!Number.isInteger(offset) || offset < 0 || offset > 100000) return { error: "offset 必须是非负整数。" };
  if (!Number.isInteger(limit) || limit < 1 || limit > 200) return { error: "limit 必须是 1 到 200 的整数。" };
  let matched = 0;
  const selected = [];
  const filterBlock = Boolean(filters.blockType || filters.metric);
  const matchBlock = block => (!filters.blockType || block.type === filters.blockType)
    && (!filters.metric || String(block.metric ?? "") === filters.metric);
  const includeAllBlocks = Boolean(filters.sectionId || filters.sectionTitle) && !filterBlock;
  for (const chapter of chapters) {
    if (filters.chapterId && String(chapter.id) !== filters.chapterId) continue;
    if (filters.chapterTitle && norm(chapter.title) !== norm(filters.chapterTitle)) continue;
    (chapter.sections ?? []).forEach((section, sectionIndex) => {
      if (filters.sectionId && String(section.id) !== filters.sectionId) return;
      if (filters.sectionTitle && norm(section.title) !== norm(filters.sectionTitle)) return;
      const source = Array.isArray(section.blocks) ? section.blocks : [];
      if (filterBlock && !source.some(matchBlock)) return;
      matched++;
      if (matched <= offset || selected.length >= limit) return;
      const blocks = [];
      if (includeAllBlocks || filterBlock) {
        source.forEach((block, index) => {
          if (matchBlock(block)) blocks.push({ ...block, no: block.no ?? index + 1 });
        });
      }
      selected.push({
        chapter: { id: String(chapter.id), title: chapter.title ?? "" },
        section: {
          id: String(section.id), title: section.title ?? "", renderer: section.renderer ?? null,
          position: sectionIndex + 1, blockCount: blockCount(section), storedBlocks: Array.isArray(section.blocks),
        },
        blocks, includeAllBlocks,
      });
    });
  }
  return {
    totals: structureTotals(chapters), matched, offset, end: offset + selected.length,
    hasMore: offset + selected.length < matched, items: selected,
  };
}

export function totalText({ chapters, sections, blocks }) {
  const text = [`${chapters} 章`];
  text.push(sections == null ? "小节总数未知" : `${sections} 节`);
  text.push(blocks == null ? "内容块总数未知" : `${blocks} 块`);
  return text.join("、");
}

export function blockCount(sec) {
  const b = sec?.blocks;
  if (Array.isArray(b)) return b.length;
  return Number.isSafeInteger(b) && b >= 0 ? b : null;
}
