import { editableFindings } from "./findings.ts";
import type {
  MetricPreviewResult,
  ReportPreview,
  ReportRunResult,
  SettingsPayload,
} from "./types";

import type { components } from "./api-types.gen";
import type { ChatMessage, ChatQueueAction, ChatQueueState } from "./chat/types";
import { parseDesignCard, type DesignCard } from "./chat/designCards.ts";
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

export type ESMonthSource = Schemas["ESMonthSource"];
export function getESMonthSource(profile: string) {
  return jsonFetch<ESMonthSource | null>(`/api/profiles/${encodeURIComponent(profile)}/es-month-append/source`);
}
export function reviewESMonthAppend(profile: string, selection: Schemas["ESMonthSelection"]) {
  return jsonFetch<Schemas["ESMonthReview"]>(`/api/profiles/${encodeURIComponent(profile)}/es-month-append/review`, {
    method: "POST", body: JSON.stringify(selection),
  });
}
export function commitESMonthAppend(profile: string, selection: Schemas["ESMonthCommit"]) {
  return jsonFetch<Schemas["ESMonthReceipt"]>(`/api/profiles/${encodeURIComponent(profile)}/es-month-append/commit`, {
    method: "POST", body: JSON.stringify(selection),
  });
}

export type MigrationPlan = Schemas["MigrationCheck"];
export type MigrationCandidate = Schemas["CandidateResponse"];

export function checkMigration(profile: string, mode: "copy" | "bind", target?: string) {
  return jsonFetch<MigrationPlan>(`/api/profile-migration/${encodeURIComponent(profile)}/check`, {
    method: "POST", body: JSON.stringify({ mode, ...(mode === "bind" ? { target } : {}) }),
  });
}
export function recoverableMigrations(profile: string) {
  return jsonFetch<Schemas["InterruptedCandidate"][]>(`/api/profile-migration/${encodeURIComponent(profile)}/recoverable`);
}

export function migrateCandidate(profile: string, step: "prepare" | "status" | "activate" | "discard", token: string, targetName?: string) {
  return jsonFetch<MigrationCandidate>(`/api/profile-migration/${encodeURIComponent(profile)}/${step}`, {
    method: "POST", body: JSON.stringify({ token, ...(targetName ? { targetName: targetName.trim() } : {}) }),
  });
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
  previewKey?: string,
  signal?: AbortSignal,
): Promise<ReportPreview> {
  const query = new URLSearchParams({ profile });
  if (refresh) query.set("refresh", "true");
  if (structure) query.set("structure", "true");
  if (mock) query.set("mock", "true");
  if (reuse && structure && !mock) query.set("reuse", "true");
  return jsonFetch<ReportPreview>(
    `/api/reports/preview?${query}`,
    previewKey ? { signal, cache: "no-store", headers: { "X-DAT-Preview-Key": previewKey } }
      : refresh || structure || mock ? { cache: "no-store" } : undefined,
  ).then(editableFindings);
}


export type PreviewProgress = Schemas["PreviewProgressResponse"];

export function fetchPreviewProgress(profile: string, previewKey: string, signal: AbortSignal) {
  return jsonFetch<PreviewProgress | null>(`/api/reports/preview-progress?${new URLSearchParams({ profile })}`, {
    headers: { "X-DAT-Preview-Key": previewKey }, cache: "no-store", signal,
  });
}

const openingPreviews = new Map<string, Promise<ReportPreview>>();
export function fetchOpeningPreview(profile: string, mock: boolean): Promise<ReportPreview> {
  return shareRead(openingPreviews, JSON.stringify([profile, mock]), () =>
    fetchPreview(profile, false, !mock, mock, !mock));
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
  existingIndex?: string,
  blankStructureCopy?: Schemas["BlankStructureCopy"],
): Promise<Schemas["ProfileCreated"]> {
  return jsonFetch("/api/profiles", {
    method: "POST",
    body: JSON.stringify({ name, from, title, fields, group_field: groupField, engine, analysis,
      existing_index: existingIndex, blank_structure_copy: blankStructureCopy }),
  });
}

export function checkBlankStructure(name: string, signal?: AbortSignal) {
  return jsonFetch<Schemas["BlankStructure"]>(`/api/profile-sources/${encodeURIComponent(name)}/blank-structure`, { signal });
}

export function checkExistingIndex(index: string, signal?: AbortSignal) {
  return jsonFetch<Schemas["ExistingIndex"]>("/api/profile-sources/existing-index/check", {
    method: "POST", body: JSON.stringify({ index }), signal,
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

export function renameProfile(
  name: string,
  title: string
): Promise<Schemas["ProfileRenamed"]> {
  return jsonFetch(`/api/profiles/${encodeURIComponent(name)}/title`, {
    method: "PUT",
    body: JSON.stringify({ title }),
  });
}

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
  source: string;
  /** 对上的字段名；空串表示还没对上 */
  target: string;
  status: string;
  candidates: string[];
  required: boolean;
  samples?: string[];
  sampleType?: string;
}

export interface HeaderMapping {
  fieldLabels?: Record<string, string>;
  rows: HeaderMatchRow[];
  missingRequired: string[];
  /** 档案里有定义、但文件里没对应列的（不阻塞） */
  unusedFields: string[];
  extraColumns: string[];
  ok: boolean;
  fields: string[];
  required: string[];
}

export interface FileProblem {
  kind: string;
  severity: "blocking" | "warning";
  message: string;
  fix: string;
}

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
  sourceRows?: number;
  archive?: ArchiveSummary;
  archiveToken?: string;
  reusableRows?: number;
  previousMapping?: Record<string, string>;
  revision: string;
  sha256: string;
  filename: string;
  headers: string[];
  mapping: HeaderMapping;
  check?: FileCheck;
}

export function discardArchive(token?: string) {
  if (!token) return;
  void fetch("/api/operations/discard-archive", {
    method: "POST", body: new URLSearchParams({ token }), keepalive: true,
  }).catch(() => undefined);
}

export async function readImportHeaders(name: string, file: File, signal?: AbortSignal): Promise<HeaderPreview> {
  const form = new FormData();
  form.append("file", file);
  const res = await fetch(`/api/profiles/${encodeURIComponent(name)}/import/headers`, {
    method: "POST",
    body: form,
    signal,
  });
  if (!res.ok) {
    let detail = `${res.status}`;
    try {
      const j = await res.json();
      if (j?.detail) detail = String(j.detail);
    } catch {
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
    }
    throw new Error(detail);
  }
  return res.json();
}

export type LedgerColumn = Schemas["LedgerColumn"];
export type LedgerSheet = Schemas["LedgerSheet"];
export type Ledger = Schemas["Ledger"];
export type LedgersResult = Schemas["LedgersResult"];

export type LedgerTransferOptions = Schemas["LedgerTransferOptions"];
export function fetchLedgerTransfers(profile: string): Promise<LedgerTransferOptions> {
  return jsonFetch(`/api/profiles/${encodeURIComponent(profile)}/ledgers/transfers`);
}

export function fetchLedgers(profile: string): Promise<LedgersResult> {
  return jsonFetch(`/api/profiles/${encodeURIComponent(profile)}/ledgers`);
}

const openingLedgers = new Map<string, Promise<LedgersResult>>();
export function fetchOpeningLedgers(profile: string): Promise<LedgersResult> {
  return shareRead(openingLedgers, profile, () => fetchLedgers(profile));
}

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

export function dryRunLedgers(
  profile: string,
  config: Record<string, unknown>,
  limit = 5,
  signal?: AbortSignal,
  review?: { headerReviewMode: "snapshot" | "live" | "verify"; profileRevision: string;
    reviewKey?: string; headerReviewToken?: string },
): Promise<Schemas["LedgerPreview"]> {
  return jsonFetch(`/api/profiles/${encodeURIComponent(profile)}/ledgers/dry-run`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ config, limit, ...review }),
    signal,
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

export function cancelPreview(profile: string, key: string, kind: "metrics" | "reports") {
  return jsonFetch<boolean>(`/api/${kind}/preview?${new URLSearchParams({profile})}`, {
    method:"DELETE", keepalive:true, headers: {"X-DAT-Preview-Key":key},
  });
}

export type HistoryListPreview = Schemas["HistoryListPreview"];

export function previewHistoryList(file: File, sheet: string, signal: AbortSignal): Promise<HistoryListPreview> {
  const form = new FormData();
  form.set("file", file);
  if (sheet) form.set("sheet", sheet);
  return jsonFetch("/api/history-list/preview", { method: "POST", body: form, headers: {}, signal });
}

export function previewMetric(
  profile: string,
  metric: Record<string, unknown>,
  allowLLM = false,
  scopeRevision?: string,
  trialFor?: string,
  request?: {key: string; signal: AbortSignal},
): Promise<MetricPreviewResult> {
  return jsonFetch("/api/metrics/preview", {
    method: "POST",
    ...(request && {
      signal: request.signal,
      headers: {"Content-Type":"application/json", "X-DAT-Preview-Key":request.key},
    }),
    body: JSON.stringify({ profile, metric, allowLLM, scopeRevision, trialFor }),
  });
}

export function previewSummaryInputs(profile: string, metric: Record<string, unknown>): Promise<MetricPreviewResult> {
  return jsonFetch("/api/metrics/preview", {
    method: "POST", body: JSON.stringify({profile, metric, summaryInputsOnly: true}),
  });
}

export type MetricRevisionReceipt = Readonly<{ before: string; after: string }>;

export async function createMetric(
  profile: string,
  id: string,
  module: string,
  params: Record<string, unknown>,
  inputs?: Record<string, string>,
  expectedCleaning?: string,
  edit?: { expected: string; removed?: string[] },
): Promise<Schemas["MetricCreated"] & { revision: MetricRevisionReceipt | null }> {
  let revision: MetricRevisionReceipt | null = null;
  const created = await jsonFetch<Schemas["MetricCreated"]>(`/api/profiles/${encodeURIComponent(profile)}/metrics`, {
    method: "POST",
    body: JSON.stringify({
      id, module, ...(module === "aggregate" ? { analysis: params } : { params }),
      ...(inputs ? { inputs } : {}), ...(expectedCleaning ? {expected_cleaning:expectedCleaning} : {}),
      ...(edit ? {expected_metric:edit.expected, remove_params:edit.removed ?? []} : {}),
    }),
  }, res => {
    const before = res.headers.get("X-DAT-Revision-Before");
    const after = res.headers.get("X-DAT-Revision-After");
    if (before && after) revision = { before, after };
  });
  return { ...created, revision };
}

export function artifactUrl(jobId: string, name: string): string {
  return `${BASE}/api/reports/jobs/${encodeURIComponent(jobId)}/files/${encodeURIComponent(name)}`;
}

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

export function fetchJob(jobId: string, signal?: AbortSignal): Promise<ReportJob> {
  return jsonFetch(`/api/reports/jobs/${encodeURIComponent(jobId)}`, { cache: "no-store", signal });
}

export function stopReportJob(jobId: string): Promise<ReportJob> {
  return jsonFetch(`/api/reports/jobs/${encodeURIComponent(jobId)}/cancel`, { method: "POST" });
}

export function resumeReportJob(jobId: string, mode: "continue" | "discard" | "restart"): Promise<ReportJob> {
  return jsonFetch(`/api/reports/jobs/${encodeURIComponent(jobId)}/resume`, {
    method: "POST", body: JSON.stringify({mode}),
  });
}

export type SourceCheck = Schemas["SourceCheck"];
export function saveReportMonth(profile: string, month: string, expectedRevision: string):
  Promise<{ok: boolean; month: string; revision: string}> {
  return jsonFetch(`/api/profiles/${encodeURIComponent(profile)}/report-month`, {
    method: "PUT", headers: { "Content-Type": "application/json" },
    body: JSON.stringify({month, expectedRevision}),
  });
}


export function checkProfileSource(profile: string, { includeStats = true, signal }: { includeStats?: boolean; signal?: AbortSignal } = {}): Promise<SourceCheck> {
  return jsonFetch(`/api/profiles/${encodeURIComponent(profile)}/source-check?includeStats=${includeStats}`, { signal });
}

export interface MetricFinding {
  kind: string;
  severity: "blocking" | "warning" | "info";
  target: string;
  message: string;
  where?: string[];
  fix?: string;
}

export interface MetricCheck {
  ok: boolean;
  status: "passed" | "incomplete" | "blocked" | "failed";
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
  findingGaps?: number;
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
export type ArchiveSelection = Schemas["ArchiveSelection"];
export type ProfileChangeProposal = { kind: "rename-profile"; title: string }
  | { kind: "edit-field"; field: string; change: "rename" | "type" | "alias"; value: string };
export type WorkbookFile = { jobId: string; filename: string } | { directory: string; path: string }
  | { selection: ArchiveSelection };

function selectedArchiveURL(item: ArchiveSelection, which = "", extras: Record<string, string> = {}) {
  const query = new URLSearchParams({ archive: item.archive, kind: item.format, filename: item.filename,
    version: item.version, ...extras });
  return `/api/profiles/${encodeURIComponent(item.profile)}/archive-selection${which}?${query}`;
}

export function fetchSelectedArchive(item: ArchiveSelection, signal?: AbortSignal): Promise<ArchiveSelection> {
  return jsonFetch(selectedArchiveURL(item), { signal });
}

export const selectedArchiveFileURL = (item: ArchiveSelection) => BASE + selectedArchiveURL(item, "/file");

export function fetchSheet(file: WorkbookFile, sheet: number, signal: AbortSignal): Promise<WorkbookPreview> {
  if ("selection" in file) return jsonFetch(selectedArchiveURL(file.selection, "/sheets", { sheet: String(sheet) }), { signal });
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

export function fetchHistoryImportCandidates(): Promise<HistoryImportCandidates> {
  return jsonFetch(`/api/reports/history/import-candidates`);
}

export function fetchReportHistory(profile?: string, signal?: AbortSignal): Promise<ReportHistory> {
  const q = profile ? `?profile=${encodeURIComponent(profile)}` : "";
  return jsonFetch(`/api/reports/history${q}`, { cache: "no-store", signal });
}

export function fetchHistoryFiles(name: string): Promise<HistoryFiles> {
  return jsonFetch(`/api/reports/history/${encodeURIComponent(name)}/list`);
}

export type ChapterTerminology = Schemas["ChapterTerminology"];

export async function openTerminologyReview(profile: string, archive: string, kind: "markdown" | "html" | "docx",
                                            filename: string, signal?: AbortSignal) {
  const base = `/api/profiles/${encodeURIComponent(profile)}`;
  const query = new URLSearchParams({ archive, kind, filename });
  const info = await jsonFetch<ArchiveSelection>(`${base}/archive-selection?${query}`, { signal });
  query.set("version", info.version);
  const url = `${base}/report-terminology?${query}`;
  return { url, checks: await jsonFetch<ChapterTerminology[]>(url, { signal }) };
}

export function recheckTerminology(url: string, metric: string) {
  return jsonFetch<ChapterTerminology>(url, { method: "POST", body: JSON.stringify({ metric }) });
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

export function historyFileUrl(name: string, rel: string, inline = false): string {
  const q = new URLSearchParams({ path: rel });
  if (inline) q.set("inline", "1");
  return `${BASE}/api/reports/history/${encodeURIComponent(name)}/files?${q.toString()}`;
}

export function chatWithAI(payload: Schemas["ChatRequest"]): Promise<Schemas["ChatResponse"]> {
  return jsonFetch("/api/chat", {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export type ChatHistoryRow = {
  imageCount?: number;
  referenceLabel?: string;
  trialReceipt?: ChatMessage["trialReceipt"];
  thinkingLevel?: string;
  supplements?: string[];
  steps?: {id: string; tool: string; state: "done" | "failed"; ms?: number; error?: string; summary?: string}[];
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
  | { kind: "formalProfile"; change: ProfileChangeProposal }
  | { kind: "archiveSelection"; selection: ArchiveSelection }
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
      position?: number;
      summary: string;
    }
  | {
      kind: "moveSection";
      chapterId: string;
      chapterTitle?: string;
      sectionId: string;
      sectionTitle?: string;
      position: number;
      summary: string;
    }
  | {
      kind: "moveBlock";
      sectionId: string;
      sectionTitle?: string;
      chapterId?: string;
      blockIndex: number;
      position: number;
      summary: string;
    }
  | {
      kind: "duplicateBlock";
      sectionId: string;
      sectionTitle?: string;
      chapterId?: string;
      blockIndex: number;
      summary: string;
    }
  | {
      kind: "updateBlock";
      sectionId: string;
      sectionTitle?: string;
      chapterId?: string;
      blockIndex: number;
      metric?: string;
      patch?: Record<string, unknown>;
      summary: string;
    }
  | {
      kind: "ledgerProposal";
      ledgerKey: string;
      config: Record<string, unknown>;
      isNew: boolean;
      summary: string;
      baseText?: string;
      baseRevision?: string;
    }
);

export function changeQueue(conversationId: string, controlId: string, action: ChatQueueAction | "stop", text: string, signal?: AbortSignal, messageId?: string) {
  return jsonFetch<{ok: boolean}>("/api/chat/queue", {
    method: "POST", body: JSON.stringify({ conversationId, controlId, action, text, messageId }), signal,
  });
}

export type ToolStep = {
  summary?: string;
  target?: string;
  stepId: string;
  tool: string;
  state: "running" | "done" | "failed";
  ms?: number;
  stage?: string;
  error?: string | null;
};

export async function chatWithAIStream(
  payload: {
    conversationId: string;
    text: string;
    profile?: string;
    context?: Record<string, unknown>;
    maintenance?: "compact";
    images?: Schemas["ChatImage"][];
    imageService?: string;
  },
  handlers: {
    onDelta?: (delta: string) => void;
    onTool?: (tool: string) => void;
    onToolStep?: (step: ToolStep) => void;
    onDraftOp?: (op: DraftOp) => void;
    onQueue?: (queue: ChatQueueState) => void;
    onUiCard?: (card: DesignCard) => void;
    onSupplement?: (text: string) => void;
    onSettled?: () => void;
    onNotice?: (notice: ChatNotice) => void;
    signal?: AbortSignal;
    onAborted?: () => void;
    onDone?: (final: {
      content: string;
      model: string | null;
      thinkingLevel?: string | null;
      toolsUsed: string[];
      toolSteps?: ChatHistoryRow["steps"];
      modelFallback?: boolean;
      requestedModel?: string | null;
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

      let nl = buf.indexOf("\n");
      while (nl >= 0) {
        const line = buf.slice(0, nl).trim();
        buf = buf.slice(nl + 1);
        if (line) {
          try {
            const obj = JSON.parse(line);
            if (obj.uiCard) {
              const card = parseDesignCard(obj.uiCard);
              if (card) handlers.onUiCard?.(card);
            } else if (obj.queue && Array.isArray(obj.queue.steering) && Array.isArray(obj.queue.followUp)) {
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
          }
        }
        nl = buf.indexOf("\n");
      }
    }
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

export type EvidenceInfo = {id:string;version:number;mode:string;title:string;rowCount:number;createdAt:string;completeReceipts?:boolean};
export type EvidenceInventory = {sources:EvidenceInfo[]; schemas:Record<string,{title:string;keys:string[];required:string[];fields:Record<string,string>}>; limit:number};
export type EvidenceFile = {sheets:string[];sheet:string;headers:string[]};
export type EvidenceReceipt = {token:string;nextVersion:number;rowCount:number;previousRows:number;newKeys:number;missingKeys:number;duplicateRows:number;fields:string[];completeReceipts?:boolean};
const evidencePath=(profile:string)=>"/api/profiles/"+encodeURIComponent(profile)+"/auxiliary-evidence";
export const auxiliaryEvidence={
  list:(profile:string)=>jsonFetch<EvidenceInventory>(evidencePath(profile)),
  headers:(profile:string,file:File,sheet:string,header:number)=>{
    const form=new FormData();form.set("file",file);form.set("sheet",sheet);form.set("header_row",String(header));
    return jsonFetch<EvidenceFile>(evidencePath(profile)+"/headers",{method:"POST",headers:{},body:form});
  },
  rows:(profile:string,source:string,mode:string,version:number)=>
    jsonFetch<{rows:Record<string,unknown>[];fields:string[];completeReceipts:boolean}>(evidencePath(profile)+"/version/"+encodeURIComponent(source)+"/"+version+"?mode="+encodeURIComponent(mode)),
  version:(profile:string,selection:Record<string,unknown>,file?:File,token?:string)=>{
    const form=new FormData();form.set("selection",JSON.stringify(selection));
    if(file)form.set("file",file);if(token)form.set("token",token);
    return jsonFetch<{review?:EvidenceReceipt;saved?:EvidenceInfo}>(evidencePath(profile)+"/version",{method:"POST",headers:{},body:form});
  },
};

export type ProfileImportReview = Schemas["ProfileImportCheck"];

export function profileImportRequest(files: File[], directory: boolean, name: string, sourceIndex: string): Promise<ProfileImportReview>;
export function profileImportRequest(files: File[], directory: boolean, name: string, sourceIndex: string,
  reviewed: ProfileImportReview, confirmed: boolean): Promise<Schemas["ProfileImportReceipt"]>;
export async function profileImportRequest(files: File[], directory: boolean, name: string, sourceIndex: string,
  reviewed?: ProfileImportReview, confirmed?: boolean) {
  const body = new FormData();
  body.append("name", name);
  body.append("source_index", sourceIndex);
  files.forEach(file => {
    body.append("files", file);
    if (directory) body.append("paths", file.webkitRelativePath);
  });
  if (reviewed) {
    body.append("checked_name", reviewed.name);
    body.append("digest", reviewed.digest);
    body.append("reviewed_source", String(confirmed === true));
  }
  const res = await fetch("/api/profile-import/" + (reviewed ? "commit" : "check"), { method: "POST", body });
  if (!res.ok) {
    const data = await res.json().catch(() => ({}));
    throw new Error(typeof data.detail === "string" ? data.detail : "方案导入请求失败，请检查文件后再试");
  }
  return res.json();
}

const metricScopes = (profile: string) => "/api/profiles/" + encodeURIComponent(profile) + "/metric-scopes";
export const loadMetricScopes = (profile: string, signal?: AbortSignal) =>
  jsonFetch<Schemas["ScopeCatalog"]>(metricScopes(profile), {signal});
export const previewMetricScope = (profile: string, body: Schemas["ScopePreviewRequest"]) =>
  jsonFetch<Schemas["ScopePreviewResult"]>(metricScopes(profile)+"/preview", {
    method:"POST", headers:{"Content-Type":"application/json"}, body:JSON.stringify(body),
  });
export const applyMetricScope = (profile: string, body: Schemas["ScopeApplyRequest"]) =>
  jsonFetch<Schemas["ScopeApplied"]>(metricScopes(profile)+"/apply", {
    method:"POST", headers:{"Content-Type":"application/json"}, body:JSON.stringify(body),
  });
