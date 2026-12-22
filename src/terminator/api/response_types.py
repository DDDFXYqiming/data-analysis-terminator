"""JSON 响应契约。NotRequired 表示分支中没有该键，和显式返回 null 区分。"""

from typing import Any, Literal

from pydantic import BaseModel
from typing_extensions import NotRequired, TypedDict

from terminator.report_findings import FindingReview


ProfileCreated = TypedDict("ProfileCreated", {"ok": bool, "name": str, "from": str | None})


class DatasetVersion(TypedDict):
    datasetId: str
    version: int
    rowCount: int
    createdAt: str
    imported: int
    mode: Literal["initial", "append", "replace", "merge"]


class DatasetState(TypedDict):
    datasetId: str
    version: int
    rowCount: int
    createdAt: str | None
    writable: bool
    versions: list[DatasetVersion]


class GenerationMetricWork(TypedDict):
    metric: str
    work: Literal["reuse", "scan", "query", "derive"]
    model: bool
    reason: Literal["verified", "not_verified", "dependency", "model", "incomplete", "raw_sample", "unavailable",
                    "coverage_unknown", "snapshot_recompute", "snapshot_verified"]
    estimatedRows: NotRequired[int]
    scanRound: NotRequired[int]
    scanRounds: NotRequired[int]
    snapshotNote: NotRequired[str]


class SourceCheck(TypedDict):
    engine: NotRequired[Literal["duckdb", "elasticsearch"]]
    readOnly: NotRequired[bool]
    targetMonth: NotRequired[str | None]
    filterCount: NotRequired[int]
    dataset: NotRequired[DatasetState]
    ok: bool
    profile: str
    index: str
    reachable: bool
    indexExists: bool | None
    reportPeriod: str
    matchedRows: NotRequired[int | None]
    estimatedSeconds: NotRequired[int | None]
    timingRangeSeconds: NotRequired[tuple[int, int] | None]
    timingSamples: NotRequired[int]
    resumableMetrics: NotRequired[int]
    generationWork: NotRequired[list[GenerationMetricWork]]
    reportMonths: NotRequired[list[str]]
    reportMonthsUnavailable: NotRequired[bool]
    requiredFields: list[str]
    missingFields: list[str]
    typesDeclared: bool
    llmMetrics: list[str]
    llmModel: str | None


class PlanFinding(TypedDict):
    kind: str
    where: str | None
    hint: str
    metric: NotRequired[str | None]


class MetricPlanCheck(TypedDict):
    ok: bool
    findings: list[PlanFinding]
    order: list[str]
    cycle: list[str]
    metric_count: int


class ProfilePlanCheck(TypedDict):
    ok: bool
    findings: list[PlanFinding]
    name: str
    title: str
    fields: list[dict[str, str]]
    metrics: list[Any]
    chapters: list[Any]
    sections: dict[str, Any]
    metric_count: int
    chapter_count: int
    section_count: int
    renderers: list[str]


class SemanticField(TypedDict):
    """方案字段的类型、用途、来源表头和校验规则。dimension 表示维度，measure 表示度量。"""

    name: str
    type: str
    role: Literal["dimension", "measure"]
    required: bool
    alias: NotRequired[str]
    format: NotRequired[str]
    key: NotRequired[str]
    default: NotRequired[str]
    sample: NotRequired[str]
    notEmpty: NotRequired[bool]


class QueryField(TypedDict):
    name: str
    type: str
    alias: NotRequired[str]


class ProfileEditorContext(TypedDict):
    """画布就绪后使用的指标定义与字段候选，不含版式、源文件和写入版本。"""

    parts: dict[str, dict[str, Any]]
    groupFields: list[str]
    fields: list[SemanticField]
    queryFields: list[QueryField]


class ProfileDetail(TypedDict):
    dataset: NotRequired[DatasetState]
    revision: str
    name: str
    parts: dict[str, dict[str, Any] | None]
    raw: dict[str, str]
    files: dict[str, str]
    groupFields: NotRequired[list[str]]
    dimensions: NotRequired[list[str]]
    measures: NotRequired[list[str]]
    fields: NotRequired[list[SemanticField]]
    queryFields: NotRequired[list[QueryField]]


class WriteResult(TypedDict):
    ok: bool
    written: list[str]


class MetricCreated(BaseModel):
    model_config = {"extra": "allow"}

    ok: bool
    id: str
    written: list[str]


class ProfileSaved(WriteResult):
    reloadedParts: list[str]


class ProfileRenamed(TypedDict):
    ok: bool
    title: str
    unchanged: NotRequired[bool]
    written: NotRequired[list[str]]


class InspectField(TypedDict):
    name: str
    type: Literal["number", "datetime", "string", "empty"]
    sample: list[str]


class InspectResult(TypedDict):
    ok: bool
    filename: str
    sheets: list[str]
    activeSheet: str | None
    rowSampleCount: int
    fields: list[InspectField]


class ArchiveFile(TypedDict):
    name: str
    status: Literal["full", "partial", "skipped"]
    reason: NotRequired[str]
    rows: NotRequired[int]
    missing: NotRequired[list[str]]
    extra: NotRequired[list[str]]


class ArchiveSummary(TypedDict):
    baseline: str
    entries: int
    tables: int
    full: int
    partial: int
    skipped: int
    rows: int
    files: list[ArchiveFile]
    updated: NotRequired[int]


class DataImported(TypedDict):
    dataset: NotRequired[DatasetVersion]

    ok: bool
    filename: str
    index: str
    total: int
    success: int
    failed: int
    recreated: bool
    added: NotRequired[int]
    updated: NotRequired[int]
    skipped: NotRequired[int]
    targetRows: NotRequired[int]
    conversionIssues: NotRequired[dict[str, Any] | None]
    fieldsRecognized: NotRequired[list[str]]
    archive: NotRequired[ArchiveSummary]


class LedgerColumn(TypedDict):
    key: str
    label: str
    options: dict[str, Any]


class LedgerSheet(TypedDict):
    sheetName: str
    rows: str
    columns: list[LedgerColumn]
    options: dict[str, Any]


class Ledger(TypedDict):
    key: str
    metric: str
    sheets: list[LedgerSheet]
    options: dict[str, Any]


class LedgersResult(TypedDict):
    revision: str
    profile: str
    count: int
    ledgers: list[Ledger]


class LedgerTransferOption(BaseModel):
    section: str
    sectionTitle: str
    index: int
    sheet: str
    title: str
    reason: str | None = None


class LedgerTransferOptions(BaseModel):
    revision: str
    candidates: list[LedgerTransferOption]


class LedgersSaved(WriteResult):
    count: int


class LedgerColumnCheck(TypedDict):
    column: int
    label: str
    key: str
    status: Literal["missing", "partial", "all_null", "present"]
    missing: int
    nulls: int
    zeros: int
    candidates: list[str]


class LedgerExportScope(TypedDict):
    source: str
    returned: int | None
    filtered: int | None
    remaining: int | None
    upstream: Literal["limited", "declared", "unknown"]
    implicitLimit: bool
    canExpand: bool


class SheetPreview(TypedDict):
    ledger: str
    metric: NotRequired[str]
    sheetIndex: NotRequired[int]
    sheetName: NotRequired[str]
    header: NotRequired[list[str]]
    rows: NotRequired[list[list[Any]]]
    totalRows: NotRequired[int]
    scopeNote: NotRequired[str]
    exportScope: NotRequired[LedgerExportScope]
    columnChecks: NotRequired[list[LedgerColumnCheck]]
    columnError: NotRequired[str]
    truncated: NotRequired[bool]
    mock: NotRequired[bool]
    mockReason: NotRequired[str]
    error: NotRequired[str]


class LedgerPreview(TypedDict):
    profile: str
    limit: int
    sheets: list[SheetPreview]
    headerReviewToken: NotRequired[str]
    headerReviewMode: NotRequired[Literal["snapshot", "live", "verify"]]


class ChatResponse(TypedDict):
    content: str
    model: str | None
    thinking_level: str | None
    toolsUsed: list[str]
    conversationId: str
    model_fallback: NotRequired[bool]
    requested_model: NotRequired[str | None]
    trialReceipt: NotRequired[dict[str, str]]


class JobArtifact(TypedDict):
    name: str
    path: str
    size: int
    rel: str


class ReportJob(TypedDict):
    id: str
    profile: str
    status: Literal["queued", "running", "cancelling", "cancelled", "done", "error", "interrupted"]
    progress: int
    canCancel: NotRequired[bool]
    canResume: NotRequired[bool]
    completedStages: NotRequired[list[str]]
    resumeReason: NotRequired[str]
    stopRequestedAt: NotRequired[float]
    stage: NotRequired[str]
    stageLabel: NotRequired[str]
    message: NotRequired[str]
    done: NotRequired[int]
    total: NotRequired[int]
    startedAt: NotRequired[float]
    updatedAt: NotRequired[float]
    logs: list[str]
    outputs: list[JobArtifact]
    findingReview: NotRequired[FindingReview]
    error: str | None
    createdAt: float
    finishedAt: float | None
    stale: bool
    staleReason: str | None


class SettingsSaved(TypedDict):
    ok: bool
    written: int
    applied: list[str]


class ConnectionTest(TypedDict):
    """数据源和模型服务的独立连接测试结果。"""

    ok: bool
    kind: Literal["es", "model", "models"]
    models: NotRequired[list[str]]
    message: str
    latency_ms: NotRequired[int]


class FieldsSaved(TypedDict):
    """写入后重新读取的字段定义及关联引用的更新情况。"""

    ok: bool
    written: list[str]
    fields: list[SemanticField]
    renamedRefs: NotRequired[int]


class FieldRef(TypedDict):
    """一处字段引用。`path` 形如 `metrics.metrics[3].sub_agg.field`。"""

    path: str
    field: str


class FieldOwner(TypedDict):
    owner: str
    paths: list[str]
    count: int


class FieldImpact(TypedDict):
    """字段删除、改名或类型变更影响的引用位置。"""

    field: str
    change: str
    currentType: str
    references: list[FieldRef]
    count: int
    byOwner: list[FieldOwner]
    blockers: list[str]
