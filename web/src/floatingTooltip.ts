type ChartTip = {
  formatter?: (params: unknown) => string;
  textStyle?: Record<string, unknown>;
  [key: string]: unknown;
};

export function floatingTooltip(tip?: ChartTip) {
  if (!tip) return tip;
  const format = tip.formatter;
  return {
    ...tip,
    renderMode: "html" as const,
    className: "dat-chart-tip",
    confine: true,
    borderWidth: 1,
    borderRadius: 13,
    padding: [10, 14],
    textStyle: { ...tip.textStyle, color: "var(--ink)", fontSize: 13 },
    ...(typeof format === "function" && {
      formatter: (params: unknown) => {
        const content = document.createElement("div");
        content.textContent = format(params);
        content.style.whiteSpace = "pre-line";
        return content;
      },
    }),
  };
}
