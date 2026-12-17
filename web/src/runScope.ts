export function runScope(month: string, matchedRows: number | null | undefined, metrics: unknown, local: boolean) {
  const count = matchedRows == null ? "暂时无法统计" : `${matchedRows.toLocaleString("zh-CN")} 条`;
  const range = month || "全部月份";
  const configured = Array.isArray(metrics) ? metrics : [];
  const allMonths = month && !local ? configured.filter(metric => metric?.scope === "all").length : 0;
  const note = allMonths
    ? `${allMonths} 个指标${allMonths === configured.length ? "均" : ""}设为「全部月份」，按各自条件取数。`
    : local ? "各指标再按筛选条件计算。" : "";
  return { range, count, note };
}
