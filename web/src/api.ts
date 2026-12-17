import type {
  MetricPreviewResult,
  ReportPreview,
  ReportRunResult,
  SettingsPayload,
} from "./types";

import type { components } from "./api-types.gen";
import type { ChatMessage } from "./chat/types";
import { finalNotices, isChatNotice, type ChatNotice } from "./chat/notices.ts";
import type { ChatTrace } from "./chat/telemetry";

type Schemas = components["schemas"];

const BASE = "";

export function humanError(e: unknown): string {
  const raw = e instanceof Error ? e.message : String(e ?? "");
  const m = /"detail"\s*:\s*"((?:[^"\\]|\\.)*)"/.exec(raw);
  if (m) {
    try {
      return JSON.parse(`"${m[1]}"`);
    } catch {
      return m[1];
    }
  }
  return raw || "操作失败";
}

/** 带状态码的请求错误。预览页要靠 404 区分「还没运行过」和真的失败。 */
export class ApiError extends Error {
  status: number;

  constructor(status: number, message: string) {
    super(message);
    this.name = "ApiError";
    this.status = status;
  }
}

/** 只供工作台打开时的只读请求使用；不重试保存、生成或主动取数。 */
export function isBackendStartupError(error: unknown): boolean {
  return error instanceof ApiError ? [502, 503, 504].includes(error.status) : error instanceof TypeError;
}

export async function readWhenBackendReady<T>(
  read: () => Promise<T>, signal: AbortSignal, waiting?: () => void, delays = [800, 1600, 2500],
): Promise<T> {
  for (let i = 0; ; i++) {
    signal.throwIfAborted();
    try { return await read(); }
    catch (error) {
      if (signal.aborted || !isBackendStartupError(error) || i >= delays.length) throw error;
      waiting?.();
      await new Promise<void>(resolve => {
        const done = () => {
          clearTimeout(timer);
          signal.removeEventListener("abort", done);
          resolve();
        };
        const timer = setTimeout(done, delays[i]);
        signal.addEventListener("abort", done, { once: true });
      });
    }
  }
}

async function jsonFetch<T>(path: string, init?: RequestInit, onResponse?: (res: Response) => void): Promise<T> {
  const res = await fetch(BASE + path, {
    headers: { "Content-Type": "application/json" },
    ...init,
  });
  onResponse?.(res);
  if (!res.ok) {
    const text = await res.text().catch(() => "");
    throw new ApiError(
      res.status,
      `${res.status} ${res.statusText} ${text.slice(0, 200)}`
    );
  }
  return (await res.json()) as T;
}

let profilesInFlight: Promise<Schemas["ProfilesResponse"]> | null = null;
export function fetchProfiles(): Promise<Schemas["ProfilesResponse"]> {
  if (profilesInFlight) return profilesInFlight;
  const pending = jsonFetch<Schemas["ProfilesResponse"]>("/api/profiles");
  profilesInFlight = pending;
  void pending.finally(() => { if (profilesInFlight === pending) profilesInFlight = null; }).catch(() => {});
  return pending;
}

/**
 * 结构模式只读配置，sample=true 的块含版式示意。主动取数使用默认模式。
 *
 * #59：`mock=true` 是「用示例数据预览」开关 —— 整份响应用示例数据，不碰 ES。
 * 与 structure 互斥时 mock 优先（后端 `structure_only = structure and not mock`）。
 */
export function fetchPreview(
  profile: string,
  refresh = false,
  structure = false,
  mock = false,
  reuse = false,
): Promise<ReportPreview> {
  const query = new URLSearchParams({ profile });
  if (refresh) query.set("refresh", "true");
  if (structure) query.set("structure", "true");
  if (mock) query.set("mock", "true");
  if (reuse && structure && !mock) query.set("reuse", "true");
  return jsonFetch(
    `/api/reports/preview?${query}`,
    refresh || structure || mock ? { cache: "no-store" } : undefined,
  );
}


/** 只合并打开工作台时在途的同方案、同来源读取。主动取数、保存后刷新不进这里。 */
const openingPreviews = new Map<string, Promise<ReportPreview>>();
export function fetchOpeningPreview(profile: string, mock: boolean): Promise<ReportPreview> {
  return shareRead(openingPreviews, JSON.stringify([profile, mock]), () =>
    fetchPreview(profile, false, !mock, mock));
}

const editorContexts = new Map<string, Promise<Schemas["ProfileEditorContext"]>>();
export function fetchEditorContext(profile: string): Promise<Schemas["ProfileEditorContext"]> {
  return shareRead(editorContexts, profile, () => jsonFetch(
    `/api/profiles/${encodeURIComponent(profile)}/editor-context`,
  ));
}

function shareRead<T>(inFlight: Map<string, Promise<T>>, key: string, load: () => Promise<T>): Promise<T> {
  const existing = inFlight.get(key);
  if (existing) return existing;
  const pending = load();
  inFlight.set(key, pending);
  void pending.finally(() => inFlight.delete(key)).catch(() => {});
  return pending;
}

let modulesInFlight: Promise<Schemas["ModulesResponse"]> | null = null;
export function fetchModules(): Promise<Schemas["ModulesResponse"]> {
  if (modulesInFlight) return modulesInFlight;
  const pending = jsonFetch<Schemas["ModulesResponse"]>("/api/modules");
  modulesInFlight = pending;
  void pending.finally(() => { if (modulesInFlight === pending) modulesInFlight = null; }).catch(() => {});
  return pending;
}

export function fetchProfile(profile: string): Promise<Schemas["ProfileDetail"]> {
  return jsonFetch(`/api/profiles/${encodeURIComponent(profile)}`);
}

export function saveProfileFields(
  profile: string,
  fields: Array<{ name: string; type: string; role: string; required: boolean; alias?: string; format?: string }>,
  expectedRevision?: string,
): Promise<Schemas["FieldsSaved"]> {
  return jsonFetch(`/api/profiles/${encodeURIComponent(profile)}/fields`, {
    method: "PUT",
    body: JSON.stringify({ fields, expectedRevision }),
  });
}

export function fetchFieldImpact(
  profile: string,
  field: string,
  change: "delete" | "rename" | "retype" = "delete",
  newType?: string,
): Promise<Schemas["FieldImpact"]> {
  const params = new URLSearchParams({ field, change });
  if (newType) params.set("newType", newType);
  return jsonFetch(
    `/api/profiles/${encodeURIComponent(profile)}/field-impact?${params.toString()}`,
  );
}

export function saveGroupField(profile: string, metricId: string, oldField: string, field: string) {
  return jsonFetch<Schemas["WriteResult"]>(`/api/profiles/${encodeURIComponent(profile)}/group-field`, {
    method: "PUT",
    body: JSON.stringify({ metric_id: metricId, old_field: oldField, field }),
  });
}

export function saveProfile(
  profile: string,
  parts: Record<string, unknown>,
  onRequestId?: (requestId: string | null) => void,
  expectedRevision?: string,
): Promise<Schemas["ProfileSaved"]> {
  return jsonFetch(`/api/profiles/${encodeURIComponent(profile)}`, {
    method: "PUT",
    body: JSON.stringify({ parts, expectedRevision }),
  }, res => onRequestId?.(res.headers.get("X-Request-ID")));
}

export type ProfileField = Schemas["PoolField"] & {
  role: NonNullable<Schemas["PoolField"]["role"]>;
  type: Exclude<Schemas["PoolField"]["type"], "empty">;
};

export type AnalysisSetup = Schemas["AnalysisSetup"];
export type DatasetState = Schemas["DatasetState"];

export function createProfile(
  name: string,
  from?: string,
  title?: string,
  fields?: ProfileField[],
  groupField?: string,
  engine?: "duckdb" | "elasticsearch",
  analysis?: AnalysisSetup,
): Promise<Schemas["ProfileCreated"]> {
  return jsonFetch("/api/profiles", {
    method: "POST",
    body: JSON.stringify({ name, from, title, fields, group_field: groupField, engine, analysis }),
  });
}

function profilePlanBody(plan: ProfilePlan) {
  const body: Record<string, unknown> = { name: plan.name.trim() };
  const title = (plan.title ?? "").trim();
  if (title) body.title = title;
  const fields = (plan.fields ?? []).map((f) => ({
    name: f.name.trim(),
    type: f.type,
    role: f.role,
    ...(f.alias?.trim() ? { alias: f.alias.trim() } : {}),
  }));
  if (fields.length) body.fields = fields;
  const metrics = plan.metrics ?? [];
  if (metrics.length) {
    body.metrics = metrics;
    body.chapters = plan.chapters ?? [];
    body.sections = plan.sections ?? {};
  }
  return body;
}

export function checkProfilePlan(plan: ProfilePlan, signal: AbortSignal): Promise<Schemas["ProfilePlanCheck"]> {
  return jsonFetch("/api/profiles/plan-check", {
    method: "POST", body: JSON.stringify(profilePlanBody(plan)), signal,
  });
}

export function createProfileFromPlan(plan: ProfilePlan, engine?: "duckdb"): Promise<Schemas["ProfileCreated"]> {
  return jsonFetch("/api/profiles", {
    method: "POST", body: JSON.stringify({ ...profilePlanBody(plan), engine }),
  });
}

/**
 * 改 profile 的**显示名**（`report.yaml` 的 `title`），不动目录名。
 *
 * 为什么只改显示名：目录名同时是 URL 参数（`?profile=mock_library`）、
 * ES 索引前缀、报告产物路径。跟着一起改的话，一个人改名字会让所有分享链接
 * 失效、历史产物对不上。业务人员要的是「我看得懂这个叫什么」，不是
 * 「帮我重构目录结构」。
 *
 * 校验全在后端（空白 / 超长 / 非法字符 / 重名），前端只把它的原话显示出来 ——
 * 同一套规则写两遍迟早会不一致，而且后端的规则才是真正生效的那条。
 */
export function renameProfile(
  name: string,
  title: string
): Promise<Schemas["ProfileRenamed"]> {
  return jsonFetch(`/api/profiles/${encodeURIComponent(name)}/title`, {
    method: "PUT",
    body: JSON.stringify({ title }),
  });
}

/** 读表头的返回结构 */
export type ProfileDetail = Schemas["ProfileDetail"];
export type InspectField = Schemas["InspectField"];
export type InspectResult = Schemas["InspectResult"];

/**
 * 上传一个 Excel 只读表头。
 *
 * 刻意不用 jsonFetch —— 那个函数固定发 JSON，而这里要 multipart。
 * 服务端读完即丢，不落盘、不导入。
 */
export async function inspectData(file: File, signal?: AbortSignal): Promise<InspectResult> {
  const form = new FormData();
  form.append("file", file);
  const res = await fetch("/api/data/inspect", { method: "POST", body: form, signal });
  if (!res.ok) {
    let detail = `${res.status}`;
    try {
      const j = await res.json();
      detail = j.detail || detail;
    } catch {
      /* 非 JSON 响应就只报状态码 */
    }
    throw new Error(detail);
  }
  return res.json();
}

export interface ConversionIssue {
  field: string;
  /** Excel 行号：表头第 1 行，数据从第 2 行起 */
  row?: number;
  reason: string;
}

export interface ConversionIssues {
  total: number;
  byField: Record<string, Record<string, number>>;
  examples: ConversionIssue[];
  message: string;
}

export type DataImported = Schemas["DataImported"] & {
  conversionIssues?: ConversionIssues | null;
};

export interface HeaderMatchRow {
  /** 文件里真实写着的列名，一个字没改 */
  source: string;
  /** 对上的字段名；空串表示还没对上 */
  target: string;
  /** `exact` / `alias` / `normalized` / `ambiguous` / `unmatched` */
  status: string;
  /** `ambiguous` 时的候选字段 */
  candidates: string[];
  required: boolean;
  samples?: string[];
  /**
   * 从样例推断的类型：`datetime` / `number` / `text` / `mixed` / `empty`。
   * **只用于显示，不参与匹配** —— 它帮你判断指得对不对，不会替你指。
   */
  sampleType?: string;
}

export interface HeaderMapping {
  fieldLabels?: Record<string, string>;
  rows: HeaderMatchRow[];
  /** 必填字段里，没有任何列对上的 */
  missingRequired: string[];
  /** 档案里有定义、但文件里没对应列的（不阻塞） */
  unusedFields: string[];
  /** 文件里有、没有字段认领的列 */
  extraColumns: string[];
  ok: boolean;
  fields: string[];
  required: string[];
}

export interface FileProblem {
  /** `empty_file` / `header_only` / `wrong_sheet` / `header_row_offset` / `blank_header` / `missing_required` / `unsupported_format` */
  kind: string;
  severity: "blocking" | "warning";
  /** 哪里不对 */
  message: string;
  /** 怎么改 —— 只说错不说改，用户还是卡着 */
  fix: string;
}

/** 文件格式信息。区分「格式不支持」和「内容有问题」。 */
export interface FileFormatInfo {
  supported: boolean;
  extensions?: string[];
  sheetCount?: number;
  activeSheet?: string | null;
  rowSampleCount?: number;
}

export interface FileCheck {
  problems: FileProblem[];
  format: FileFormatInfo;
}

export type ArchiveSummary = Schemas["ArchiveSummary"];

export interface HeaderPreview {
  dataset?: DatasetState;
  rowCount?: number;
  archive?: ArchiveSummary;
  archiveToken?: string;
  revision: string;
  sha256: string;
  filename: string;
  headers: string[];
  mapping: HeaderMapping;
  check?: FileCheck;
}

export function discardArchive(token?: string) {
  if (!token) return;
  // 页面退出未送达时，服务端仍在 10 分钟后自动释放。
  void fetch("/api/operations/discard-archive", {
    method: "POST", body: new URLSearchParams({ token }), keepalive: true,
  }).catch(() => undefined);
}

export async function readImportHeaders(name: string, file: File): Promise<HeaderPreview> {
  const form = new FormData();
  form.append("file", file);
  const res = await fetch(`/api/profiles/${encodeURIComponent(name)}/import/headers`, {
    method: "POST",
    body: form,
  });
  if (!res.ok) {
    let detail = `${res.status}`;
    try {
      const j = await res.json();
      if (j?.detail) detail = String(j.detail);
    } catch {
      /* 保留状态码 */
    }
    throw new Error(detail);
  }
  return (await res.json()) as HeaderPreview;
}

export async function saveFieldAliases(
  name: string,
  aliases: Record<string, string>,
): Promise<{ ok: boolean; changed: string[]; fieldAliases: Record<string, string> }> {
  const res = await fetch(`/api/profiles/${encodeURIComponent(name)}/field-aliases`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ aliases }),
  });
  if (!res.ok) {
    let detail = `${res.status}`;
    try {
      const j = await res.json();
      if (j?.detail) detail = String(j.detail);
    } catch {
      /* 保留状态码 */
    }
    throw new Error(detail);
  }
  return res.json();
}

export async function importProfileData(
  name: string,
  file: File,
  options: { recreate?: boolean; signal?: AbortSignal; mapping?: Record<string, string> } = {},
): Promise<DataImported> {
  const form = new FormData();
  form.append("file", file);
  // 只在用户真的确认过映射时才带这个字段 —— 不传就是原行为。
  if (options.mapping !== undefined) {
    form.append("mapping", JSON.stringify(options.mapping));
  }
  const query = options.recreate ? "?recreate=true" : "";
  const res = await fetch(`/api/profiles/${encodeURIComponent(name)}/import${query}`, {
    method: "POST",
    body: form,
    signal: options.signal,
  });
  if (!res.ok) {
    let detail = `${res.status}`;
    try {
      const j = await res.json();
      detail = j.detail || detail;
    } catch {
      /* 非 JSON 响应就只报状态码 */
    }
    throw new Error(detail);
  }
  return res.json();
}

/** 台账配置。台账是正文之外的另一套结构，读 `render.ledgers`。 */
export type LedgerColumn = Schemas["LedgerColumn"];
export type LedgerSheet = Schemas["LedgerSheet"];
export type Ledger = Schemas["Ledger"];
export type LedgersResult = Schemas["LedgersResult"];

export function fetchLedgers(profile: string): Promise<LedgersResult> {
  return jsonFetch(`/api/profiles/${encodeURIComponent(profile)}/ledgers`);
}

const openingLedgers = new Map<string, Promise<LedgersResult>>();
export function fetchOpeningLedgers(profile: string): Promise<LedgersResult> {
  return shareRead(openingLedgers, profile, () => fetchLedgers(profile));
}

/**
 * 写回 `render.ledgers`。
 *
 * 后端只替换 `render.ledgers` 这一个键，其余 render 字段（theme / components /
 * content_templates）原样保留 —— 台账和主题、正文模板是并列的，改一个不该动另一个。
 */
export function saveLedgers(
  profile: string,
  ledgers: Record<string, unknown>
): Promise<Schemas["LedgersSaved"]> {
  return jsonFetch(`/api/profiles/${encodeURIComponent(profile)}/ledgers`, {
    method: "PUT",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ ledgers, replace: true }),
  });
}

/**
 * 按台账配置跑一遍取数，回前几行。
 *
 * 台账的列绑定是 `rows`（取哪个数组）+ `columns`（按 key 取哪些字段），
 * 这两样对不对**只有真拿到数据才知道**。这个端点复用 xlsx 写盘前那一步
 * （`preview_sheet`），但不碰 openpyxl、不写文件 —— 所见即产物。
 *
 * `config` 传草稿即可，不用先保存。
 * 数据源不可达时会回退 mock 数据，返回里带 `mock: true` + `mockReason`。
 */
export function dryRunLedgers(
  profile: string,
  config: Record<string, unknown>,
  limit = 5
): Promise<Schemas["LedgerPreview"]> {
  return jsonFetch(`/api/profiles/${encodeURIComponent(profile)}/ledgers/dry-run`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ config, limit }),
  });
}

export function fetchSettings(): Promise<SettingsPayload> {
  return jsonFetch("/api/settings");
}

export function saveSettings(
  settings: Record<string, unknown>
): Promise<Schemas["SettingsSaved"]> {
  return jsonFetch("/api/settings", {
    method: "PUT",
    body: JSON.stringify({ settings }),
  });
}

export interface ConnectionTestResult {
  ok: boolean;
  kind: "es" | "model" | "models";
  models?: string[];
  message: string;
  latency_ms?: number;
}

export function testConnection(
  kind: ConnectionTestResult["kind"],
  settings: Record<string, string>
): Promise<ConnectionTestResult> {
  return jsonFetch("/api/settings/test-connection", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ kind, settings, checkChat: kind === "model" }),
  });
}

export function previewMetric(
  profile: string,
  metric: Record<string, unknown>,
  allowLLM = false,
  scopeRevision?: string,
  trialFor?: string,
): Promise<MetricPreviewResult> {
  return jsonFetch("/api/metrics/preview", {
    method: "POST",
    body: JSON.stringify({ profile, metric, allowLLM, scopeRevision, trialFor }),
  });
}

export function createMetric(
  profile: string,
  id: string,
  module: string,
  params: Record<string, unknown>,
  inputs?: Record<string, string>,
  expectedCleaning?: string
): Promise<Schemas["MetricCreated"]> {
  return jsonFetch(`/api/profiles/${encodeURIComponent(profile)}/metrics`, {
    method: "POST",
    body: JSON.stringify(module === "aggregate" ? { id, module, analysis: params } : { id, module, params, ...(inputs ? { inputs } : {}), ...(expectedCleaning ? {expected_cleaning:expectedCleaning} : {}) }),
  });
}

export function artifactUrl(jobId: string, name: string): string {
  return `${BASE}/api/reports/jobs/${encodeURIComponent(jobId)}/files/${encodeURIComponent(name)}`;
}

/** 按扩展名判断产物类型，决定下载后的打开方式。 */
export function artifactKind(name: string): "markdown" | "html" | "docx" | "xlsx" | "other" {
  const ext = name.toLowerCase().split(".").pop() || "";
  if (ext === "md") return "markdown";
  if (ext === "html" || ext === "htm") return "html";
  if (ext === "docx") return "docx";
  if (ext === "xlsx" || ext === "xls") return "xlsx";
  return "other";
}

export function runReport(profile: string): Promise<ReportRunResult> {
  return jsonFetch("/api/reports/run", {
    method: "POST",
    body: JSON.stringify({ profile }),
  });
}

export type LatestReport = components["schemas"]["ReportLatestResponse"];

export type ReportJob = Schemas["ReportJob"];

export function fetchJob(jobId: string): Promise<ReportJob> {
  return jsonFetch(`/api/reports/jobs/${encodeURIComponent(jobId)}`);
}

export type SourceCheck = Schemas["SourceCheck"];

export function checkProfileSource(profile: string): Promise<SourceCheck> {
  return jsonFetch(`/api/profiles/${encodeURIComponent(profile)}/source-check?includeStats=true`);
}

export interface MetricFinding {
  kind: string;
  /** `blocking` 会影响产物；`warning` / `info` 只是提醒。 */
  severity: "blocking" | "warning" | "info";
  target: string;
  message: string;
  /** 出在哪个章节/小节/台账，只有 missing_metric 才有。 */
  where?: string[];
  fix?: string;
}

export interface MetricCheck {
  ok: boolean;
  checked: {
    metrics?: number;
    referenced?: number;
    fields?: {
      index?: string;
      esMappingAvailable?: boolean;
      declaredCount?: number;
      esFieldCount?: number;
    };
  };
  findings: MetricFinding[];
}

export function checkProfileMetrics(profile: string): Promise<MetricCheck> {
  return jsonFetch(`/api/profiles/${encodeURIComponent(profile)}/metric-check`);
}

export interface JobSummary {
  id: string;
  profile: string | null;
  status: string;
  progress: number;
  createdAt: number | null;
  finishedAt: number | null;
  outputs: number;
  error: string | null;
}

export function fetchRecentJobs(profile: string, limit = 5): Promise<{ ok: boolean; jobs: JobSummary[] }> {
  const query = new URLSearchParams({ profile, limit: String(limit) });
  return jsonFetch(`/api/reports/jobs?${query}`);
}

export function fetchLatestReport(profile: string): Promise<LatestReport> {
  return jsonFetch(`/api/reports/latest?profile=${encodeURIComponent(profile)}`);
}

export type WorkbookPreview = Schemas["WorkbookPreview"];
export type WorkbookFile = { jobId: string; filename: string } | { directory: string; path: string };

export function fetchSheet(file: WorkbookFile, sheet: number, signal: AbortSignal): Promise<WorkbookPreview> {
  const query = new URLSearchParams({ sheet: String(sheet) });
  if ("jobId" in file) {
    query.set("filename", file.filename);
    return jsonFetch(`/api/reports/jobs/${encodeURIComponent(file.jobId)}/sheets?${query}`, { signal });
  }
  query.set("path", file.path);
  return jsonFetch(`/api/reports/history/${encodeURIComponent(file.directory)}/sheets?${query}`, { signal });
}

export type ReportHistory = components["schemas"]["ReportHistoryResponse"];
export type HistoryEntry = components["schemas"]["HistoryEntryModel"];
export type HistoryFiles = components["schemas"]["HistoryFilesResponse"];
export type HistoryImportCandidates = components["schemas"]["HistoryImportCandidatesResponse"];
export type HistoryImportCandidate = components["schemas"]["HistoryImportCandidateModel"];

/** #48：允许导入目录下可选的报告目录（后端扫 `import/` 与 TERMINATOR_IMPORT_ROOTS）。 */
export function fetchHistoryImportCandidates(): Promise<HistoryImportCandidates> {
  return jsonFetch(`/api/reports/history/import-candidates`);
}

/**
 * `outputs/` 下的历史产物。
 *
 * 和 `fetchLatestReport` 的区别是**它不看内存**：`latest` 只查当前进程的
 * 任务表，服务一重启就空；这个直接扫磁盘，所以 CLI 跑出来的、
 * 或重启前生成的报告都能找回来。
 */
export function fetchReportHistory(profile?: string): Promise<ReportHistory> {
  const q = profile ? `?profile=${encodeURIComponent(profile)}` : "";
  return jsonFetch(`/api/reports/history${q}`);
}

export function fetchHistoryFiles(name: string): Promise<HistoryFiles> {
  return jsonFetch(`/api/reports/history/${encodeURIComponent(name)}/list`);
}

export function adoptHistoryReport(
  name: string,
  profile: string,
  title = ""
): Promise<HistoryEntry> {
  return jsonFetch(`/api/reports/history/${encodeURIComponent(name)}/adopt`, {
    method: "POST",
    body: JSON.stringify({ profile, title }),
  });
}

export function importHistoryReport(payload: {
  source: string;
  profile?: string;
  title?: string;
  on_conflict?: "reject" | "rename";
}): Promise<HistoryEntry> {
  return jsonFetch("/api/reports/history/import", {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

/**
 * 历史产物里某个文件的 URL。
 *
 * `rel` 是相对产物目录的路径（`html/report.html`），后端会再校验一次
 * 「必须仍在那个目录里」，所以这里不需要（也不该）自己拼绝对路径。
 */
export function historyFileUrl(name: string, rel: string, inline = false): string {
  const q = new URLSearchParams({ path: rel });
  if (inline) q.set("inline", "1");
  return `${BASE}/api/reports/history/${encodeURIComponent(name)}/files?${q.toString()}`;
}

/**
 * AI 对话—— 转发到后端的 Pi agent。
 *
 * 形状跟 Pi 走：一段对话一个 `conversationId`，历史由 Pi 自己维护，
 * 这里不传 messages 数组。`context` 是编辑器上下文，
 * 让模型知道「这一节」是哪一节。
 */
export function chatWithAI(payload: Schemas["ChatRequest"]): Promise<Schemas["ChatResponse"]> {
  return jsonFetch("/api/chat", {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

/** 服务端按会话落盘的对话行（issue #536：刷新页面后恢复历史用）。 */
export type ChatHistoryRow = {
  referenceLabel?: string;
  trialReceipt?: ChatMessage["trialReceipt"];
  thinkingLevel?: string;
  supplements?: string[];
  steps?: {id: string; tool: string; state: "done" | "failed"}[];
  role: "user" | "assistant";
  at?: string;
  text?: string;
  content?: string;
  model?: string | null;
  modelFallback?: boolean;
  requestedModel?: string | null;
  restarted?: boolean;
  restoredTurns?: number;
  notices?: ChatNotice[];
};

const historyInFlight = new Map<string, Promise<ChatHistoryRow[]>>();
export function fetchChatHistory(conversationId: string, profile: string): Promise<ChatHistoryRow[]> {
  const key = `${profile}\u0000${conversationId}`;
  const existing = historyInFlight.get(key);
  if (existing) return existing;
  const pending = fetch(`/api/chat/history?conversationId=${encodeURIComponent(conversationId)}&profile=${encodeURIComponent(profile)}`)
    .then(async res => {
      if (!res.ok) throw new Error(`对话历史回读失败（${res.status}）`);
      const data = await res.json();
      if (!Array.isArray(data?.messages)) return [];
      return data.messages.map((row: ChatHistoryRow) => ({ ...row, notices: finalNotices(row.notices) }));
    });
  historyInFlight.set(key, pending);
  void pending.finally(() => { if (historyInFlight.get(key) === pending) historyInFlight.delete(key); }).catch(() => {});
  return pending;
}

export type PlanField = {
  name: string;
  type: string;
  role: string;
  alias?: string;
};

export type ProfilePlan = {
  name: string;
  title?: string;
  fields?: PlanField[];
  metrics?: Record<string, unknown>[];
  chapters?: unknown[];
  sections?: Record<string, unknown>;
};

export type DraftOp = { stepId?: string } & (
  | { kind: "operation"; action: "generate" | "import" | "save" }
  | {
      kind: "profilePlan";
      plan: ProfilePlan;
      summary?: string;
    }
  | {
      kind: "renameNode";
      key: string;
      title: string;
      targetType: "chapter" | "section";
      chapterId: string;
      sectionId: string | null;
      summary: string;
    }
  | {
      kind: "addChapter";
      title: string;
      summary: string;
    }
  | {
      kind: "addSection";
      chapterId: string;
      chapterTitle?: string;
      title: string;
      summary: string;
    }
  | {
      kind: "deleteChapter";
      chapterId: string;
      chapterTitle?: string;
      summary: string;
    }
  | {
      kind: "deleteSection";
      chapterId: string;
      chapterTitle?: string;
      sectionId: string;
      sectionTitle?: string;
      summary: string;
    }
  | {
      kind: "addBlock";
      sectionId: string;
      sectionTitle?: string;
      chapterId?: string;
      metric: string;
      blockType?: string;
      title?: string;
      /** 插入位置（1=最前；省略或超出末尾=追加到末尾）。issue #531 */
      position?: number;
      summary: string;
    }
  | {
      kind: "moveSection";
      chapterId: string;
      chapterTitle?: string;
      sectionId: string;
      sectionTitle?: string;
      /** 目标位置，1-based（用户说「挪到第 2 个」就是这个数） */
      position: number;
      summary: string;
    }
  | {
      kind: "moveBlock";
      sectionId: string;
      sectionTitle?: string;
      chapterId?: string;
      /** 被移动的块序号，1-based */
      blockIndex: number;
      /** 目标位置，1-based */
      position: number;
      summary: string;
    }
  | {
      kind: "duplicateBlock";
      sectionId: string;
      sectionTitle?: string;
      chapterId?: string;
      /** 被复制的块序号，1-based */
      blockIndex: number;
      summary: string;
    }
  | {
      kind: "updateBlock";
      sectionId: string;
      sectionTitle?: string;
      chapterId?: string;
      /** 要改的块序号，1-based */
      blockIndex: number;
      /** 新指标 id（可选；只改配置时不传） */
      metric?: string;
      /** 要合并进 config 的键（columns / rows / label / value 等，可选） */
      patch?: Record<string, unknown>;
      summary: string;
    }
  | {
      kind: "ledgerProposal";
      /** 台账键名。已存在则视为修改，不存在则视为新增 */
      ledgerKey: string;
      /** 完整台账配置（metric + sheets），形状同 `render.ledgers.<key>` */
      config: Record<string, unknown>;
      /** 这是新增还是修改，给界面选措辞用 */
      isNew: boolean;
      summary: string;
      baseText?: string;
      baseRevision?: string;
    }
);

export function changeQueue(conversationId: string, controlId: string, action: "steer" | "followUp" | "clear" | "stop", text: string, signal?: AbortSignal) {
  return jsonFetch<{ok: boolean}>("/api/chat/queue", {
    method: "POST", body: JSON.stringify({ conversationId, controlId, action, text }), signal,
  });
}

export type ToolStep = {
  summary?: string;
  target?: string;
  stepId: string;
  tool: string;
  /** running = 进行中；done = 跑完；failed = 工具自己报了错 */
  state: "running" | "done" | "failed";
  /** 耗时（毫秒），只有结束事件带 */
  ms?: number;
  /** 当前真实阶段码 */
  stage?: string;
  /** 失败原因，只取工具返回值的前 300 字 */
  error?: string | null;
};

export async function chatWithAIStream(
  payload: {
    conversationId: string;
    text: string;
    profile?: string;
    context?: Record<string, unknown>;
    maintenance?: "compact";
  },
  handlers: {
    onDelta?: (delta: string) => void;
    onTool?: (tool: string) => void;
    onToolStep?: (step: ToolStep) => void;
    onDraftOp?: (op: DraftOp) => void;
    onQueue?: (queue: { steering: string[]; followUp: string[] }) => void;
    onSupplement?: (text: string) => void;
    onSettled?: () => void;
    onNotice?: (notice: ChatNotice) => void;
    signal?: AbortSignal;
    /** 用户主动取消（不是故障）。上层据此保留已出的内容并标记中断。 */
    onAborted?: () => void;
    onDone?: (final: {
      content: string;
      model: string | null;
      thinkingLevel?: string | null;
      toolsUsed: string[];
      toolSteps?: { id: string; tool: string; state: string }[];
      modelFallback?: boolean;
      requestedModel?: string | null;
      /** sidecar 这一轮新建了会话（旧会话已被回收）—— issue #537。 */
      restarted?: boolean;
      restoredTurns?: number;
      notices?: ChatNotice[];
      trialReceipt?: ChatMessage["trialReceipt"];
    }) => void;
    onError?: (message: string) => void;
    onTrace?: (trace: ChatTrace) => void;
  },
): Promise<void> {
  let resp: Response;
  try {
    resp = await fetch("/api/chat/stream", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
      signal: handlers.signal,
    });
  } catch (e) {
    /*
     * 用户主动取消不是错误 —— 说成「请求失败」会让人以为出了故障。
     * AbortError 单独走 onDone，由上层决定怎么收尾（比如保留已出的内容）。
     */
    if ((e as Error)?.name === "AbortError") {
      handlers.onAborted?.();
      return;
    }
    handlers.onError?.(`请求失败：${String((e as Error).message || e)}`);
    return;
  }

  const requestId = resp.headers.get("x-request-id");
  const turnId = resp.headers.get("x-dat-turn-id");
  if (requestId && turnId) handlers.onTrace?.({ requestId, turnId });
  if (!resp.ok) {
    let detail = "";
    try {
      detail = humanError(await resp.text());
    } catch {
      /* 读不出来就算了，下面用状态码 */
    }
    handlers.onError?.(`对话服务返回 ${resp.status}${detail ? `：${detail.slice(0, 200)}` : ""}`);
    return;
  }
  if (!resp.body) {
    handlers.onError?.("响应没有可读的流");
    return;
  }

  const reader = resp.body.getReader();
  const decoder = new TextDecoder();
  let buf = "";

  try {
    for (;;) {
      const { done, value } = await reader.read();
      if (done) break;
      buf += decoder.decode(value, { stream: true });

      // 按行切。最后一段可能是不完整的行，留在 buf 里等下一块。
      let nl = buf.indexOf("\n");
      while (nl >= 0) {
        const line = buf.slice(0, nl).trim();
        buf = buf.slice(nl + 1);
        if (line) {
          try {
            const obj = JSON.parse(line);
            if (obj.queue && Array.isArray(obj.queue.steering) && Array.isArray(obj.queue.followUp)) {
              handlers.onQueue?.(obj.queue);
            } else if (isChatNotice(obj.notice)) {
              handlers.onNotice?.(obj.notice);
            } else if (obj.userStopped === true && obj.aborted === true) {
              handlers.onAborted?.();
              return;
            } else if (obj.settled && !obj.done) handlers.onSettled?.();
            else if (typeof obj.supplement === "string") handlers.onSupplement?.(obj.supplement);
            else if (typeof obj.delta === "string") handlers.onDelta?.(obj.delta);
            else if (obj.draftOp && typeof obj.draftOp === "object") {
              handlers.onDraftOp?.(obj.draftOp as DraftOp);
            }
            else if (typeof obj.tool === "string") {
              const stepId = String(obj.stepId ?? obj.tool);
              const state =
                obj.stepState === "done" || obj.stepState === "failed" || obj.stepState === "running"
                  ? obj.stepState
                  : "running";
              if (state === "running") handlers.onTool?.(obj.tool);
              handlers.onToolStep?.({
                stepId,
                tool: obj.tool,
                ...(typeof obj.stepSummary === "string" ? { summary: obj.stepSummary } : {}),
                ...(typeof obj.stepTarget === "string" ? { target: obj.stepTarget } : {}),
                ...(typeof obj.stepStage === "string" ? { stage: obj.stepStage } : {}),
                state,
                ...(typeof obj.stepMs === "number" ? { ms: obj.stepMs } : {}),
                ...(typeof obj.stepError === "string" ? { error: obj.stepError } : {}),
              });
            }
            else if (typeof obj.error === "string") {
              handlers.onError?.(obj.error);
              return;
            } else if (obj.done) {
              handlers.onDone?.({
                content: String(obj.content ?? ""),
                model: obj.model ?? null,
                thinkingLevel: obj.thinking_level ?? null,
                toolsUsed: Array.isArray(obj.toolsUsed) ? obj.toolsUsed : [],
                toolSteps: Array.isArray(obj.toolSteps) ? obj.toolSteps : [],
                modelFallback: Boolean(obj.model_fallback),
                requestedModel: obj.requested_model ?? null,
                restarted: Boolean(obj.restarted),
                restoredTurns: Number.isInteger(obj.restoredTurns) && obj.restoredTurns >= 1 && obj.restoredTurns <= 32 ? obj.restoredTurns : undefined,
                notices: finalNotices(obj.notices),
                trialReceipt: obj.trialReceipt && (obj.trialReceipt.status === "attached" || obj.trialReceipt.status === "not_attached")
                  ? { status: obj.trialReceipt.status, reason: typeof obj.trialReceipt.reason === "string" ? obj.trialReceipt.reason : undefined }
                  : undefined,
              });
              return;
            }
          } catch {
            // 单行解析失败不该打断整条流：宁可漏一块增量，
            // 也不要让用户已经看到的文字全废掉。
          }
        }
        nl = buf.indexOf("\n");
      }
    }
    // 流断了但没收到 `done` —— 服务端异常退出。
    handlers.onError?.("连接中断，回复可能不完整");
  } catch (e) {
    if ((e as Error)?.name === "AbortError" || handlers.signal?.aborted) {
      handlers.onAborted?.();
      return;
    }
    handlers.onError?.(`读取回复失败：${String((e as Error).message || e)}`);
  }
}

type LinkedDataset = {label:string;datasetId:string;fields:Record<string,string>;rowCount:number;version:number;createdAt:string|null};
export type LinkedSources={primary:LinkedDataset;auxiliary:LinkedDataset};
export type LinkFileAudit={summary:Record<string,unknown>;samples:Record<string,unknown>[];note:string};
export const fetchLinkedSources=(name:string)=>jsonFetch<LinkedSources>("/api/profiles/"+encodeURIComponent(name)+"/linked-sources");
export function auditLinkedFile(name:string,file:File,candidate:string) {
  const form=new FormData();form.set("file",file);form.set("candidate",candidate);
  return jsonFetch<LinkFileAudit>("/api/profiles/"+encodeURIComponent(name)+"/linked-sources/audit-file",
    {method:"POST",headers:{},body:form});
}
export function saveLinkedDictionary(name:string,file:File,version:number) {
  const form=new FormData();form.set("file",file);form.set("expected_version",String(version));
  return jsonFetch<LinkedSources>("/api/profiles/"+encodeURIComponent(name)+"/linked-sources/auxiliary",
    {method:"POST",headers:{},body:form});
}
