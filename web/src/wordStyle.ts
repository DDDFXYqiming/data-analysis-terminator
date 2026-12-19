import type { components } from "./api-types.gen";

export type WordStylePreview = components["schemas"]["WordStylePreview"];

type LayoutFont = { size?: number };
type Layout = {
  page?: { size?: string; margin_cm?: number[] };
  fonts?: { heading?: LayoutFont; body?: LayoutFont; levels?: LayoutFont[] };
  table?: { repeat_header_row?: boolean };
  footer?: { page_number?: boolean };
};

function supplied<T extends object>(data: T): Partial<T> {
  return Object.fromEntries(Object.entries(data).filter(([, value]) => value !== null && value !== undefined)) as Partial<T>;
}

export function applyWordStyle<T extends Layout>(current: T, preview: WordStylePreview): T {
  const result = { ...current };
  if (preview.page) {
    const { size, margin_cm } = preview.page;
    result.page = { ...current.page, ...(size ? { size } : {}), ...(margin_cm ? { margin_cm } : {}) };
  }
  const headings = Object.entries(preview.headings).filter(([level]) => /^[1-4]$/.test(level));
  if (preview.body || headings.length) {
    const fonts = { ...current.fonts };
    if (preview.body) fonts.body = { ...fonts.body, ...supplied(preview.body) } as LayoutFont;
    if (headings.length) {
      const highest = Math.max(3, fonts.levels?.length ?? 0, ...headings.map(([level]) => Number(level)));
      const byLevel = Object.fromEntries(headings);
      fonts.levels = Array.from({ length: highest }, (_, i) => {
        const prior = fonts.levels?.[i] ?? {
          ...fonts.heading, size: Math.max(9, (fonts.heading?.size ?? 16) - 2 * i), bold: true,
        };
        const patch = byLevel[String(i + 1)];
        return patch ? { ...prior, ...supplied(patch) } as LayoutFont : prior;
      });
    }
    result.fonts = fonts;
  }
  if (preview.table) result.table = { ...current.table, repeat_header_row: preview.table.repeat_header_row };
  if (preview.footer) result.footer = { ...current.footer, page_number: preview.footer.page_number };
  return result;
}
