import type { components } from "./api-types.gen";

type Block = components["schemas"]["ReadingBlock"];
type Trial = components["schemas"]["TrialReview"];
export type ReadingFilter = "all" | "issues" | "pending" | "confirmed";

export function inReadingFilter(state: string, filter: ReadingFilter) {
  if (filter === "issues") return state === "需处理" || state === "待复核";
  if (filter === "pending") return state === "待确认" || state === "暂时跳过";
  if (filter === "confirmed") return state === "已确认";
  return true;
}

export function readingTrialSummary(trial: Trial) {
  if (trial.stale) return "材料已变化，历史试算待复核";
  const results = trial.periods.flatMap(period => {
    const models = (["orders", "rows"] as const).filter(key =>
      (trial.decision !== "orders" && trial.decision !== "rows") || trial.decision === key);
    const measures = models.flatMap(key => {
      const result = period[key];
      if (!result?.denominator) return [];
      const comparison = result.matches_source === true ? "与原件相符" :
        result.matches_source === false ? "与原件不符" : "原件口径未能比对";
      return [`${period.month} · ${key === "orders" ? "按订单" : "按明细行"} ${result.rate}%（${comparison}）`];
    });
    return measures.length ? measures : [period.month + " · 未得到可核对结果"];
  });
  return results.length ? "投诉率试算：" + results.join("；") : "尚未试算";
}

export function readingChecklist(blocks: Block[], confirmed: number[], decisions: components["schemas"]["ReportReview"]["decisions"] = {}) {
  const done = new Set(confirmed);
  let headings = 0, agreed = 0, pictures = 0, tables = 0, unreadPictures = 0;
  const path: string[] = [];
  const items = blocks.map((b,index) => {
    if (b.level) {
      path.length = b.level - 1;
      path.push(b.text);
      headings++;
      if (done.has(index) && !b.note && !decisions[index]?.stale) agreed++;
    }
    if (b.kind === "表格") tables++;
    if (b.kind === "图片" || b.note.startsWith("图片未读取")) {
      if (b.image) pictures++;
      else unreadPictures++;
    }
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
  const count = (filter: ReadingFilter) => items.filter(item => inReadingFilter(item.state, filter)).length;
  return {items, headings, agreed, pictures, unreadPictures, tables, count};
}
