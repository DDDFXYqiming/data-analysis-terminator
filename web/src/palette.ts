export const palette = {
  canvas: "#ffffff",
  surface: "#f4f9fd",
  surfaceSunken: "#ebf3f9",
  mist: "#ecf7ff",
  ink: "#1c3446",
  inkSecondary: "#294557",
  inkTertiary: "#506879",
  inkMuted: "#425f73",
  inkDeep: "#152f42",
  hairline: "#dfeaf1",
  hairlineSoft: "#ebf2f7",
  controlEdge: "#638196",
  primary: "#265e82",
  primaryDeep: "#204f70",
  selection: "#dceffc",
  glow: "#b7ddf6",
  skyLine: "#72afd6",
  teal: "#286858",
  warn: "#815319",
  danger: "#9a4040",
  dangerDeep: "#a03030",
} as const;

export const skins = {
  sky: palette,
  mist: {
    ...palette, surface: "#f5f8fb", surfaceSunken: "#edf2f6", selection: "#e4eef5",
    primary: "#355b74", primaryDeep: "#2c4e65", glow: "#c7ddea", skyLine: "#88acc5",
    hairline: "#e2e9ef", mist: "#eff5f9",
  },
  lake: {
    ...palette, surface: "#f0f8ff", surfaceSunken: "#e4f2fb", selection: "#cee9fb",
    primary: "#1c577c", primaryDeep: "#174866", glow: "#9dd2f6", skyLine: "#589ece",
    hairline: "#dceaf4", mist: "#e9f6ff",
  },
} as const;

export type Skin = keyof typeof skins;
export type Palette = (typeof skins)[Skin];

export const reportPalette = {
  primary: "#6056ff",
  primaryDeep: "#3b32f9",
  inkTertiary: "#868a97",
  teal: "#0e9384",
  warn: "#b8791e",
} as const;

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

export function cssVars(skin: Skin = "sky"): Record<string, string> {
  const palette = skins[skin];
  return {
    "--sky-line": palette.skyLine,
    "--sky-glow": palette.glow,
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
