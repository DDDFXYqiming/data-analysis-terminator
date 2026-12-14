/*
 * 前端类型。
 *
 * 这里的形状**部分来自后端 spec**：`ReportPreview` 直接取
 * `api-types.gen.ts` 里的 `ReportPreviewResponse`。生成物由
 *
 *     python scripts/gen_api_types.py
 *
 * 产出，源头是 `app.py` 里的 Pydantic 响应模型。
 *
 * 还没接上的部分（modules / profiles / settings）是因为后端那些端点仍返回
 * `dict[str, Any]`，spec 里是空壳 —— 生成不出比手写更好的东西。
 * 补完 `response_model` 之后同样改成从生成物取。
 */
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
  renderer: string;
  metrics: string[];
  intro: string;
  findings: Findings | null;
  blocks: Block[];
}

export interface Chapter {
  id: string;
  number: number;
  title: string;
  summary: unknown;
  guide: string;
  sections: Section[];
}

type GeneratedPreview =
  components["schemas"]["ReportPreviewResponse"];

export interface ReportPreview extends Omit<GeneratedPreview, "chapters" | "theme"> {
  /**
   * 章节列表：用下面手写的 `Chapter`（生成物里 `ChapterModel` 的
   * `summary`/`findings` 是 `unknown`，手写这边更具体）。
   */
  chapters: Chapter[];
  /** `render.theme`，由 preview 接口返回 */
  theme?: {
    name?: string;
    primary_color?: string;
    font_family?: string;
  };
}

export type MetricPreviewResult =
  components["schemas"]["MetricPreviewResponse"];

/** `/api/reports/run` 的响应 —— 从后端 spec 生成。 */
export type ReportRunResult = components["schemas"]["ReportRunResponse"];

/** 一个 module 参数 —— 从后端 spec 生成。 */
export type ParamSpec = components["schemas"]["ModuleParam"];

/** `/api/modules` 的一条 —— 从后端 spec 生成。 */
export type ModuleSchema = components["schemas"]["ModuleSchemaModel"];

/** `/api/profiles` 的一条 —— 从后端 spec 生成。 */
export type ProfileMeta = components["schemas"]["ProfileMetaModel"];

/** 单个 .env 项的脱敏状态。masked 为真时后端不给 value，只给 preview。 */
/**
 * 单个 `.env` 项的脱敏状态 —— 从后端 spec 生成。
 *
 * 两种形态看 `masked`：为真只给 `preview`，为假给 `value`。
 * 所以两个字段都是可空的。
 */
export type SettingItem = components["schemas"]["SettingItemModel"];

/** 设置页的分组 —— 从后端 spec 生成。 */
export type SettingsGroup = components["schemas"]["SettingsGroupModel"];

export type SettingsPayload = components["schemas"]["SettingsResponse"];
