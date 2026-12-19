import type { components } from "./api-types.gen";

export interface BlockData {
  id?: string;
  [key: string]: unknown;
}

export interface Block {
  type: string;
  metric: string;
  config: Record<string, unknown>;
  data: BlockData | null;
  sample?: boolean;
}

export interface FindingItem {
  metric?: string;
  text?: string;
  [key: string]: unknown;
}

export interface Findings {
  title?: string;
  items: FindingItem[];
  [key: string]: unknown;
}

export interface Section {
  id: string;
  title: string;
  headingTitle?: string | null;
  legacyTitle?: string | null;
  renderer: string;
  metrics: string[];
  intro: string;
  findings: Findings | null;
  findingsData?: BlockData | null;
  blocks: Block[];
}

export interface Chapter {
  id: string;
  number: number;
  title: string;
  headingTitle?: string | null;
  legacyTitle?: string | null;
  summary: unknown;
  guide: string;
  overview?: string;
  overviewPreview?: { source: string; text: string; issues: import("./findings").ReferenceIssue[] } | null;
  sections: Section[];
}

type GeneratedPreview =
  components["schemas"]["ReportPreviewResponse"];

export interface ReportPreview extends Omit<GeneratedPreview, "chapters" | "theme" | "numberDisplay"> {
  numberDisplay?: import("./numberDisplay").DisplayPolicy | null;
  chapters: Chapter[];
  theme?: {
    name?: string;
    primary_color?: string;
    font_family?: string;
  };
}

export type MetricPreviewResult =
  components["schemas"]["MetricPreviewResponse"];

export type ReportRunResult = components["schemas"]["ReportRunResponse"];

export type ParamSpec = components["schemas"]["ModuleParam"];

export type ModuleSchema = components["schemas"]["ModuleSchemaModel"];

export type ProfileMeta = components["schemas"]["ProfileMetaModel"];

/** 单个 .env 项的脱敏状态。masked 为真时后端不给 value，只给 preview。 */
export type SettingItem = components["schemas"]["SettingItemModel"];

export type SettingsGroup = components["schemas"]["SettingsGroupModel"];

export type SettingsPayload = components["schemas"]["SettingsResponse"];
