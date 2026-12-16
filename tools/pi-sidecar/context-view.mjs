export const CHAPTER_LIMIT = 24;
export const LOCAL_BLOCK_LIMIT = 18;

function counts(chapters) {
  let sections = 0;
  let blocks = 0;
  let complete = true;
  for (const chapter of chapters) {
    const list = chapter?.sections ?? [];
    sections += list.length;
    for (const section of list) {
      if (Array.isArray(section?.blocks)) blocks += section.blocks.length;
      else if (Number.isSafeInteger(section?.blocks) && section.blocks >= 0) blocks += section.blocks;
      else complete = false;
    }
  }
  return { chapters: chapters.length, sections, ...(complete ? { blocks } : {}) };
}

export function draftViewLines(context) {
  const chapters = context?.draftChapters;
  if (!Array.isArray(chapters)) return [];
  const total = counts(chapters);
  const lines = [
    `- 草稿结构（当前屏幕快照，${context.draftDirty ? "有未保存修改" : "与磁盘一致"}）：` +
      `合计 ${total.chapters} 章、${total.sections} 节、${total.blocks == null ? "块数未知" : `${total.blocks} 块`}（程序统计）。`,
  ];
  if (!chapters.length) {
    lines.push("  （没有章节）");
  } else {
    for (const chapter of chapters.slice(0, CHAPTER_LIMIT)) {
      const sectionCount = chapter.sections?.length ?? 0;
      lines.push(`  · ${chapter.title}（${chapter.id}） · ${sectionCount} 个小节`);
    }
    if (chapters.length > CHAPTER_LIMIT) {
      lines.push(`  （章目录只展示前 ${CHAPTER_LIMIT} 章，另有 ${chapters.length - CHAPTER_LIMIT} 章未展开；用 get_report_structure 按需查询，不能当作全篇已读。）`);
    }
  }
  const sectionId = context.sectionId == null ? "" : String(context.sectionId);
  if (sectionId) {
    let found = null;
    let parent = null;
    for (const chapter of chapters) {
      const section = (chapter.sections ?? []).find(item => String(item.id) === sectionId);
      if (section) {
        found = section;
        parent = chapter;
        break;
      }
    }
    if (!found) {
      lines.push(`- 当前关注小节 id=${sectionId} 不在本轮草稿快照中；先重新查询结构，不能按旧 id 修改。`);
    } else {
      if (!Array.isArray(found.blocks)) {
        const count = Number.isSafeInteger(found.blocks) && found.blocks >= 0 ? `共 ${found.blocks} 块` : "块数未知";
        lines.push(`- 当前关注小节：「${found.title}」（id=${found.id}），${count}；草稿只保留数量，没有块索引或配置，不能猜序号。`);
        lines.push("- 这里只含总量、有界章目录和当前小节局部索引，不等于已读全篇各节与块配置。其他章节、跨章重复或按类型/指标定位，调用 get_report_structure；广度以工具实际覆盖为准。");
        return lines;
      }
      const blocks = found.blocks;
      lines.push(`- 当前小节局部索引：「${found.title}」（id=${found.id}，所属章节「${parent.title}」id=${parent.id}），共 ${blocks.length} 块：`);
      for (const [index, block] of blocks.slice(0, LOCAL_BLOCK_LIMIT).entries()) {
        const title = block?.title ?? block?.config?.title;
        const bits = [`第${block?.no ?? index + 1}块`, block?.type, block?.metric, title].filter(Boolean).join(" · ");
        lines.push(`    · ${bits}`);
      }
      if (blocks.length > LOCAL_BLOCK_LIMIT) {
        lines.push(`    （还有 ${blocks.length - LOCAL_BLOCK_LIMIT} 块未展开；用 get_report_structure 查询该小节。）`);
      }
    }
  }
  lines.push("- 这里只含总量、有界章目录和当前小节局部索引，不等于已读全篇各节与块配置。其他章节、跨章重复或按类型/指标定位，调用 get_report_structure；广度以工具实际覆盖为准。");
  return lines;
}
