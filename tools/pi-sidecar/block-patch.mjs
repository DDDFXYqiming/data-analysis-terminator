export const chartTypes = Object.freeze(["line", "bar", "pie", "area"]);

const snakeOf = {
  chartType: "chart_type",
  chartOptions: "chart_options",
  emptyText: "empty_text",
};

export function blockPatchProblem(patch) {
  const badKeys = Object.keys(patch).filter(key => Object.hasOwn(snakeOf, key));
  if (badKeys.length) {
    const hint = badKeys.map(key => `${key} → ${snakeOf[key]}`).join("、");
    return `这些配置键不会生效，渲染器和属性栏读不到。请改用蛇形键名（${hint}）。`;
  }
  if (Object.hasOwn(patch, "chart_type") && !chartTypes.includes(patch.chart_type)) {
    return `不能识别 chart_type。请使用一个字符串，取值为 ${chartTypes.join(" / ")}。`;
  }
  return null;
}
