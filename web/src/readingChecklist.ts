import type { components } from "./api-types.gen";

type Block = components["schemas"]["ReadingBlock"];

// Each row is a location inside one immutable source, not a search for its heading text.
export function readingChecklist(blocks: Block[], confirmed: number[], decisions: components["schemas"]["ReportReview"]["decisions"] = {}) {
  const done = new Set(confirmed);
  let headings = 0, agreed = 0, pictures = 0, tables = 0;
  const path: string[] = [];
  const items = blocks.map((b,index) => {
    if (b.level) {
      path.length = b.level - 1;
      path.push(b.text);
      headings++;
      if (done.has(index)) agreed++;
    }
    if (b.kind === "表格") tables++;
    if (b.kind === "图片" || b.note.startsWith("图片未读取")) pictures++;
    const context = path.filter(Boolean).join(" / ");
    const question = b.note || (
      b.kind === "表格" && /门店|排行/.test(context + b.rows[0]?.join("")) ? "门店按什么排序？" :
      b.kind === "表格" ? "这张表的统计范围是什么？" :
      /经营建议|行动建议/.test(context) ? "下个月保留这段话吗？" :
      b.kind === "图片" ? "这张图的原始数据在哪里？" :
      b.level ? "下一期还需要这个小节吗？" : "这段内容下期需要更新吗？"
    );
    return {index, question, context, label: b.level ? b.text : b.kind + " · " + b.text.slice(0,36),
      state: b.note ? "需处理" : decisions[index]?.stale ? "待复核" : done.has(index) ? "已确认" : decisions[index]?.status==="skipped" ? "暂时跳过" : "待确认"};
  });
  return {items, headings, agreed, pictures, tables};
}
