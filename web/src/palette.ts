/** 工作台交互色。报告图表使用独立的 reportPalette，不跟随控件换肤。 */
export const palette = {
  canvas: "#ffffff",
  surface: "#f8fafc",
  surfaceSunken: "#f3f3f4",
  mist: "#f1f2f9",
  ink: "#000000",
  inkSecondary: "#0d162f",
  inkTertiary: "#626879",
  inkMuted: "#555b68",
  inkDeep: "#1a192b",
  hairline: "#e6e7ea",
  hairlineSoft: "#eef0f3",
  controlEdge: "#7a8192",
  primary: "#565780",
  primaryDeep: "#494b71",
  selection: "#edeef6",
  teal: "#286858",
  warn: "#815319",
  danger: "#9a4040",
  dangerDeep: "#a03030",
} as const;

/** 保留既有图表的缺省系列、坐标轴、排名条和阈值色，块与档案主题仍优先。 */
export const reportPalette = {
  primary: "#6056ff",
  primaryDeep: "#3b32f9",
  inkTertiary: "#868a97",
  teal: "#0e9384",
  warn: "#b8791e",
} as const;

// 分类系列用不同色相，不复用旧图的同色渐变。和 chart_docx._GROUP_COLORS 对齐。
export const groupColors = [
  reportPalette.teal, reportPalette.warn, palette.danger, reportPalette.inkTertiary,
  "#8147b5", "#217da8", "#61742a", "#c44882", "#735043", "#33475f", "#9b8319", "#527eb0",
];

export type PaletteKey = keyof typeof palette;

export function alpha(hex: string, a: number): string {
  const h = hex.replace("#", "");
  const r = parseInt(h.slice(0, 2), 16);
  const g = parseInt(h.slice(2, 4), 16);
  const b = parseInt(h.slice(4, 6), 16);
  return `rgba(${r}, ${g}, ${b}, ${a})`;
}

export function cssVars(): Record<string, string> {
  return {
    "--canvas": palette.canvas,
    "--surface": palette.surface,
    "--surface-sunken": palette.surfaceSunken,
    "--mist": palette.mist,
    "--ink": palette.ink,
    "--ink-secondary": palette.inkSecondary,
    "--ink-tertiary": palette.inkTertiary,
    "--ink-muted": palette.inkMuted,
    "--ink-deep": palette.inkDeep,
    "--ink-primary": palette.ink,
    "--hairline": palette.hairline,
    "--hairline-soft": palette.hairlineSoft,
    "--control-edge": palette.controlEdge,
    "--primary": palette.primary,
    "--primary-deep": palette.primaryDeep,
    "--focus": palette.primaryDeep,
    "--selection": palette.selection,
    "--primary-soft": palette.selection,
    "--teal": palette.teal,
    "--warn": palette.warn,
    "--danger": palette.danger,
    "--destructive": palette.danger,
    "--panel": palette.canvas,
    "--surface-raised": palette.canvas,
    "--radius-sm": "6px",
    "--report-primary": reportPalette.primary,
    "--report-primary-deep": reportPalette.primaryDeep,
    "--report-tertiary": reportPalette.inkTertiary,
    "--report-teal": reportPalette.teal,
    "--report-warn": reportPalette.warn,
  };
}
