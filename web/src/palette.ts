
export const palette = {
  /* 表面 */
  canvas: "#ffffff",
  surface: "#f8fafc",
  surfaceSunken: "#f3f3f4",

  /* 墨色 */
  ink: "#000000",
  inkSecondary: "#0d162f",
  inkTertiary: "#868a97",
  inkDeep: "#1a192b",

  /* 发丝线 */
  hairline: "#e6e7ea",
  hairlineSoft: "#eef0f3",

  /* 唯一的饱和色：一对，不是两个版本 */
  primary: "#6056ff",
  primaryDeep: "#3b32f9",

  /* 状态色 */
  teal: "#0e9384",
  warn: "#b8791e",
  danger: "#c0392b",

  /*
   * 错误边界的标题色。
   *
   * 比 `danger` 更深一档：它要和浅红的错误底一起读，`danger` 在上面偏飘。
   * 只有 `ErrorBoundary` 用，但它是**颜色**、又确实和 danger 不等值 ——
   * 留在组件里就成了色板之外的第五份硬编码。
   */
  dangerDeep: "#a03030",
} as const;

export type PaletteKey = keyof typeof palette;

/** `#6056ff` + alpha -> `rgba(96, 86, 255, 0.1)` */
export function alpha(hex: string, a: number): string {
  const h = hex.replace("#", "");
  const r = parseInt(h.slice(0, 2), 16);
  const g = parseInt(h.slice(2, 4), 16);
  const b = parseInt(h.slice(4, 6), 16);
  return `rgba(${r}, ${g}, ${b}, ${a})`;
}

/**
 * CSS 变量表。键是现有 `index.css` 里的变量名，值是同一份 palette 算出来的。
 *
 * 保留这些变量名（而不是改成 `--ant-*`）是因为 2769 行 CSS 里到处在引用它们；
 * 换名等于全量替换，风险和收益不成比例。
 */
export function cssVars(): Record<string, string> {
  return {
    "--canvas": palette.canvas,
    "--surface": palette.surface,
    "--surface-sunken": palette.surfaceSunken,

    "--ink": palette.ink,
    "--ink-secondary": palette.inkSecondary,
    "--ink-tertiary": palette.inkTertiary,
    "--ink-deep": palette.inkDeep,
    "--ink-primary": palette.ink,

    "--hairline": palette.hairline,
    "--hairline-soft": palette.hairlineSoft,

    "--primary": palette.primary,
    "--primary-deep": palette.primaryDeep,
    "--primary-soft": alpha(palette.primary, 0.1),
    "--primary-halo": alpha(palette.primary, 0.14),
    "--primary-deep-25": alpha(palette.primaryDeep, 0.25),
    "--primary-deep-32": alpha(palette.primaryDeep, 0.32),

    "--teal": palette.teal,
    "--warn": palette.warn,
    "--danger": palette.danger,
    /*
     * `--destructive` 也只出现在一处（删除按钮 hover 的红色），从来没定义过。
     * 语义就是 `danger`，别让同一个语义挂两个名字。
     */
    "--destructive": palette.danger,

    "--panel": palette.canvas,
    "--surface-raised": palette.canvas,

    /*
     * `--radius-sm` 用了 4 处，全部自带 `, 6px` 回落，所以一直「看起来对」。
     * 圆角不是颜色，但它和 antd 的 `borderRadiusSM` 是同一个值（4.8），
     * 这里按 DESIGN.md 的手感定成 6px —— 与四处回落保持一致，视觉不变。
     */
    "--radius-sm": "6px",
  };
}
