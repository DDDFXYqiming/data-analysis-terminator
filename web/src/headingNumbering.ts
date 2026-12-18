import type { Chapter } from "./types";

const digits = "零一二三四五六七八九";

export function chapterPrefix(number: number): string {
  if (number <= 0) return "";
  if (number < 10) return digits[number] + "、";
  if (number < 100) return (number < 20 ? "" : digits[Math.floor(number / 10)]) +
    "十" + (number % 10 ? digits[number % 10] : "") + "、";
  return number + "、";
}

export function sectionPrefix(chapter: number, position: number): string {
  return chapter > 0 ? chapter + "." + position + " " : "";
}

const label = (prefix: string, headingTitle: string) => headingTitle ? prefix + headingTitle : prefix.trimEnd();

export function outlineHeadings(chapters: Chapter[]): Chapter[] {
  let position = 0;
  return chapters.map(chapter => {
    const number = chapter.number > 0 ? ++position : 0;
    const headingTitle = chapter.headingTitle ?? chapter.title;
    return {
      ...chapter,
      number, headingTitle, title: label(chapterPrefix(number), headingTitle),
      sections: chapter.sections.map((section, index) => {
        const headingTitle = section.headingTitle ?? section.title;
        return { ...section, headingTitle, title: label(sectionPrefix(number, index + 1), headingTitle) };
      }),
    };
  });
}

type StoredNode = { id: string; title?: string };
type StoredChapter = StoredNode & { number?: number; sections: StoredNode[] };
type StoredReport = { heading_titles?: string; chapters?: StoredChapter[] };

/** Only a revision-checked, explicit body structure save writes the migration. */
export function saveHeadingTitles(report: StoredReport, saved: Chapter[]) {
  const legacy = report.heading_titles !== "plain-v2";
  const byId = new Map(saved.map(chapter => [String(chapter.id), chapter]));
  const migrate = (node: StoredNode, source?: { headingTitle?: string | null; legacyTitle?: string | null }) => {
    if (legacy && source?.legacyTitle != null && node.title === source.legacyTitle && source.headingTitle != null) {
      node.title = source.headingTitle;
    }
  };
  let position = 0;
  for (const chapter of report.chapters ?? []) {
    // Older unnumbered chapters may omit the field entirely.
    if ((chapter.number ?? 0) > 0) chapter.number = ++position;
    if (!legacy) continue;
    const original = byId.get(String(chapter.id));
    migrate(chapter, original);
    const sections = new Map(original?.sections.map(section => [String(section.id), section]));
    for (const section of chapter.sections) migrate(section, sections.get(String(section.id)));
  }
  report.heading_titles = "plain-v2";
}
