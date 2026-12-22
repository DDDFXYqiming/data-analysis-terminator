import BlockTransferModal from "./components/BlockTransferModal";
import { routedLedgerSheets } from "./blockTransfer";
import TrialStatus from "./components/TrialStatus";
import RecoveryConflictModal from "./components/RecoveryConflictModal";
import { useRecovery, type Changes, type RecoveryDraft } from "./editorRecovery";
import { Popover } from "antd";
import "./recovery.css";
import { confirmAction, execute, prepare, reject, OperationRecovery, type Approval } from "./operations";
import React, { useEffect, useMemo, useRef, useState } from "react";
import { useChat } from "./chat/useChat";
import type { ChatImageTurn } from "./chat/chatImages";
import type { DesignAnswer } from "./chat/designCards";
import { usePlanReview } from "./usePlanReview";
import { aliasOf, inferForms, sourceRestriction, usableModule } from "./catalogInfo";
import { blockNames, descriptions, initialConfig } from "./components/blockChoices";
import { storeDesign } from "./planDraft";
import ReportSheet from "./components/ReportSheet";
import RunProgress from "./components/RunProgress";
import ReportFindingsNotice from "./components/ReportFindingsNotice";
import { useReportRun } from "./useReportRun";
import { classifyRunError } from "./runError";
import { blockId } from "./selection";
import { useEditorSelection } from "./useEditorSelection";
import { createProposalGuard, relevantReceipts } from "./chat/receipts";
import { traceEvent, type ChatTrace } from "./chat/telemetry";
import { makeShortEdit } from "./shortEdit";
import type { Block } from "./types";
import { ChatPanel } from "./chat/ChatPanel";
import { chatReferences, type ScopeItem } from "./chat/ReferencePicker";
import PaneSplitter from "./components/PaneSplitter";
import { RightPanelEmpty } from "./components/RightPanel";
import { paneLayout } from "./paneLayout";
import { AppstoreOutlined, ExportOutlined, FileTextOutlined } from "@ant-design/icons";
import { switchPane, switchTemplateMode, switchWorkspace } from "./switchTemplateMode";
import { reducedMotion, useWorkspaceMotion } from "./motion";
import { usePaneWidth } from "./usePaneWidth";
import type { RightPanelTab } from "./components/RightPanel";
import PanelDock from "./components/PanelDock";
import { useCanvas } from "./useCanvas";
import CanvasZoom from "./components/CanvasZoom";
import { useEditorStructure } from "./useEditorStructure";
import { useProfile } from "./useProfile";
import { useModuleCatalog } from "./useModuleCatalog";
import { ArtifactPreview } from "./components/ArtifactPreview";
import type { ArchiveSelection, ProfileChangeProposal } from "./api";

type FormalProfileReview = {
  proposal: ProfileChangeProposal;
  profile: string;
  conversation: string;
  revision: string;
};
import { HistoryReports } from "./components/HistoryReports";
import ReportReviewDialog from "./components/ReportReviewDialog";
import RunConfirmModal from "./components/RunConfirmModal";
import {deliveryAnchor, resolveArchiveDelivery, useArchiveDeliveryRoute, type DeliveryLocation} from "./components/ReadingDeliveryChecks";
import ReadingOrderEvidence, {OrderEvidence, orderEvidenceToken, type OrderAnchor, type EvidenceFocus, type EvidenceSession} from "./components/ReadingOrderEvidence";
import BatchDelivery from "./components/BatchDelivery";
import {
  Alert,
  Button,
  Dropdown,
  Modal,
  Select,
  Spin,
  Tooltip,
  message,
} from "antd";
import {
  CheckOutlined,
  DatabaseOutlined,
  EyeOutlined,
  ExclamationCircleOutlined,
  HistoryOutlined,
  ReloadOutlined,
  DownOutlined,
  EllipsisOutlined,
  SettingOutlined,
  MessageOutlined,
  CloudUploadOutlined,
  EditOutlined,
  PlusOutlined,
  PlusSquareOutlined,
  LinkOutlined,
  PaperClipOutlined,
  UndoOutlined,
  RedoOutlined,
  FileSearchOutlined,
} from "@ant-design/icons";
import {
  fetchProfile,
  saveReportMonth,
  fetchProfiles,
  checkProfileSource,
  checkProfileMetrics,
  type ProfileDetail,
  type SourceCheck,
  type ReportJob,
  type MetricCheck,
  type MetricRevisionReceipt,
  artifactKind,
  artifactUrl,
  humanError,
  type DraftOp,
} from "./api";
import FirstReport from "./components/FirstReport";
import { Wordmark } from "./components/ReportArt";
import ReportsHome from "./components/ReportsHome";
import type { OnboardingAction } from "./components/ReportOnboarding";
import { checkpointName, interruptionText } from "./runProgressText";

type HomeAction = OnboardingAction | "draft" | { job: string; mode: "continue" | "restart" };
import { firstExample, recordVisit } from "./reportShelf";
import RenameProfileModal from "./components/RenameProfileModal";
import NewProfileModal from "./components/NewProfileModal";
import ProfileImportModal from "./components/ProfileImportModal";
import ImportDataModal from "./components/ImportDataModal";
import ProfileMigrationModal from "./components/ProfileMigrationModal";
import ProfileSourceInfo, { fetchedAtLabel } from "./components/ProfileSourceInfo";
import { LinkedSourcesModal } from "./components/LinkedSourcesModal";
import { AuxiliaryEvidenceModal } from "./components/AuxiliaryEvidence";
import BlockPicker from "./components/BlockPicker";
import MetricCreator from "./components/MetricCreator";
import MetricScopeMigration from "./components/MetricScopeMigration";
import Outline from "./components/Outline";
import ChapterOverview, { ChapterOverviewHeading } from "./components/ChapterOverview";
import { contentNeedsReview } from "./reportReview";
import GroupFieldEditor from "./components/GroupFieldEditor";
import Inspector from "./components/Inspector";
import { CanvasBlocks } from "./components/CanvasBlocks";
import ErrorBoundary from "./components/ErrorBoundary";
import Ledgers, { type LedgerDraftSnapshot } from "./components/Ledgers";
import FieldsTab from "./components/FieldsTab";
import { PendingChanges } from "./components/PendingChanges";
import { PlanSupplement } from "./components/PlanSupplement";
import { DeliveryRouteModal } from "./components/DeliveryRouteModal";
import { ProfilePlanReview } from "./components/ProfilePlanReview";
import OutputSettings from "./components/OutputSettings";
import Catalog from "./components/Catalog";
import SettingsForm from "./components/SettingsForm";
import { previewStatus } from "./previewStatus";
import { ReadingTools } from "./components/ReadingTools";
import { FullscreenExitOutlined, FullscreenOutlined, LoadingOutlined } from "@ant-design/icons";

import { NumberDisplayContext } from "./numberDisplayContext";
import type { DisplayPolicy } from "./numberDisplay";
import { collectMetricUses } from "./metricEdit";
import type { Section } from "./types";

const RECEIPT_CONTEXT_MAX = 30;
const cleanDraft = { dirty: false, saving: false };
const tabNames = { body: "正文", ledgers: "台账", fields: "数据结构" };


import BusinessRuleReview from "./components/BusinessRuleReview";
import { rankingSuggestion, type ChatRuleSuggestion } from "./businessRules";

function App() {
  const [manual, setManual] = useState(false);
  const selection = useEditorSelection(manual);
  const { activeSection, selected, rightPane, floatingChatOpen, dispatch, selectBlock, closePanel, onRightTabChange } = selection;
  const source = useProfile(dispatch);
  const { profiles, setProfiles, profile, preview, setPreview, loading, profileMetrics,
    metricDefs, groupFields, poolFields, fields, applyProfileMetrics, applyProfileFields, switchProfile,
    mockPreview, setMockPreview, previewMode, previewError, previewStale, refreshFeedback, lastRealSuccessAt, hasRealPreview,
    invalidateRealPreview } = source;
  const shelf = useRef({ search: "" });
  const [immersive, setImmersive] = useState(false);
  const [preferFloatingChat, setPreferFloatingChat] = useState(() => {
    try { return localStorage.getItem("terminator.chat-floating") === "true"; } catch { return false; }
  });
  useEffect(() => {
    try { localStorage.setItem("terminator.chat-floating", String(preferFloatingChat)); } catch {}
  }, [preferFloatingChat]);
  const designFromHome = useRef(false);
  const [home, setHome] = useState(!profile);
  const [homeAction, setHomeAction] = useState<{ profile: string; action: HomeAction }>();
  const [guide, setGuide] = useState("");
  const [importVersion, setImportVersion] = useState(0);
  const [settingsOpen, setSettingsOpen] = useState(false);
  const [modelSettings,setModelSettings] = useState(false);
  const [catalogTarget,setCatalogTarget] = useState({ name: "", request: 0 });
  const [historyOpen, setHistoryOpen] = useState(false);
  const [archiveDraft, setArchiveDraft] = useState<Parameters<typeof ReportReviewDialog>[0]["initialDraft"]>();
  /** #42：运行确认窗的「去配置输出格式」→ 切到正文页并打开正文输出设置（信号 +1） */
  const [outputSettingsSignal, setOutputSettingsSignal] = useState(0);
  const [runDetail, setRunDetail] = useState<ProfileDetail | null>(null);
  const [view, setView] = useState<"editor" | "catalog">("editor");
  const workspace = home ? "home" : view;
  const [awaitingExample, setAwaitingExample] = useState(false);
  const [reference, setReference] = useState("auto");
  const [catalogReference, setCatalogReference] = useState("auto");
  const catalogChat = view === "catalog";
  const chatReference = catalogChat ? catalogReference : reference;
  useEffect(() => {
    if (!home && profile && preview?.profile === profile) recordVisit(profile, "open");
  }, [home, profile, preview?.profile]);
  const [chatDraftSeed, setChatDraftSeed] = useState({ text: "", nonce: 0 });
  const designing = !catalogChat && reference === "plan";
  const previousReference = useRef("auto");
  const [submitProposal] = useState(createProposalGuard);
  const planTrace = useRef<{ trace: ChatTrace; proposalId: string; stepId?: string } | null>(null);
  const reportChat = useChat(profile, false, Boolean(profile));
  const designChat = useChat(profile, true, reference === "plan");
  const chat = designing ? designChat : reportChat;
  const chatBusy = reportChat.busy || designChat.busy;
  const dataButton = useRef<HTMLButtonElement | HTMLAnchorElement>(null);
  const chatButton = useRef<HTMLButtonElement | HTMLAnchorElement>(null);
  const closeChat = () => {
    switchPane(!floatingChatOpen && !focusMode && paneWidth.canSideBySide, () => dispatch({ type: "chat", placement: "closed" }));
    chatButton.current?.focus({ preventScroll: true });
  };
  const run = useReportRun(profile);
  const {
    running, handleRun, submitRun, runJob, runOpen, runError, artifactOpen, artifactJobId, artifactFile,
    confirmOpen, cancelConfirm, resetRunState, closeRun, showArtifact, closeArtifact,
    recovered, dismissRecovered, lostJobId, ackLost, reopenRun, stopRun, continueRun, restartRun,
  } = run;
  const [stopCandidate, setStopCandidate] = useState<{id: string; profile: string}>();
  const [stopBusy, setStopBusy] = useState(false);
  const [stopError, setStopError] = useState("");
  const askStop = () => {
    if (!runJob?.canCancel) return;
    setStopError("");
    setStopCandidate({id: runJob.id, profile: runJob.profile});
  };
  const confirmStop = async () => {
    if (!stopCandidate || stopBusy) return;
    setStopBusy(true);
    try {
      await stopRun(stopCandidate.id);
      setStopCandidate(undefined);
    } catch (error) {
      setStopError(error instanceof Error ? error.message : String(error));
    } finally {
      setStopBusy(false);
    }
  };
  const [resumeBusy, setResumeBusy] = useState(false);
  const chooseResume = async (next: () => Promise<void>) => {
    if (resumeBusy) return;
    setResumeBusy(true);
    try { await next(); } finally { setResumeBusy(false); }
  };
  const runDelivery = useArchiveDeliveryRoute(runDetail, profile, confirmOpen);
  const [ruleProfile, setRuleProfile] = useState("");
  const [ruleSeed,setRuleSeed]=useState<Extract<ChatRuleSuggestion,{kind:"ranking"}>>();
  const [readingEvidence, setReadingEvidence] = useState<{session:EvidenceSession;target:OrderAnchor}>();
  const [focusedEvidence, setFocusedEvidence] = useState<{profile:string;conversation:string;label:string;token:string}>();
  const previousEvidence = useRef<typeof readingEvidence>(undefined);
  const evidenceOrigin = useRef<HTMLElement|null>(null);
  const evidenceRequest = useRef<AbortController|null>(null);
  useEffect(() => {
    setReadingEvidence(undefined);setFocusedEvidence(undefined);previousEvidence.current=undefined;
    return () => evidenceRequest.current?.abort();
  }, [profile]);
  const [deliveryJump,setDeliveryJump]=useState<DeliveryLocation>();
  const [deliveryReturn,setDeliveryReturn]=useState<DeliveryLocation>();
  const returnToDelivery=deliveryReturn?.profile===profile ? deliveryReturn : undefined;
  useEffect(()=>{setDeliveryReturn(undefined);setDeliveryJump(undefined);},[profile]);
  const [runSource, setRunSource] = useState<SourceCheck | null>(null);
  const [migrationProfile, setMigrationProfile] = useState("");
  const [sourceInfoProfile, setSourceInfoProfile] = useState("");
  const [timing, setTiming] = useState<{ id: string; source: SourceCheck | null }>();
  const historyTiming = timing?.id === runJob?.id ? timing?.source ?? undefined : undefined;
  const [runCheckError, setRunCheckError] = useState("");
  const [checkAttempt, setCheckAttempt] = useState(0);
  const [runMetrics, setRunMetrics] = useState<MetricCheck | null>(null);
  useEffect(() => {
    setRunDetail(null);
    setRunSource(null);
    setRunCheckError("");
    if (!confirmOpen) return;
    let alive = true;
    fetchProfile(profile)
      .then((d) => { if (alive) setRunDetail(d); })
      .catch(() => { if (alive) setRunCheckError("读取方案失败，请检查方案后重试"); });
    checkProfileSource(profile)
      .then((s) => { if (alive) setRunSource(s); })
      .catch(() => { if (alive) setRunCheckError("检查数据源失败，请检查服务后重试"); });
    setRunMetrics(null);
    checkProfileMetrics(profile)
      .then((m) => { if (alive) setRunMetrics(m); })
      .catch(() => { if (alive) setRunMetrics({ ok: false, status: "failed", checked: {}, findings: [] }); });
    return () => { alive = false; };
  }, [profile, confirmOpen, checkAttempt]);
  const [editorTab, setEditorTab] = useState<"body" | "ledgers" | "fields">("body");
  const [ledgerProposal, setLedgerProposal] = useState<{
    ledgerKey: string;
    config: Record<string, unknown>;
    isNew: boolean;
    summary: string;
    baseText?: string;
    baseRevision?: string;
    stepId?: string;
    trace?: ChatTrace;
    draftId?: string;
  } | null>(null);
  const liveLedgerProposal = useRef(ledgerProposal);
  liveLedgerProposal.current = ledgerProposal;
  const { scrollRef, canvasZoom, setCanvasZoom, effectiveZoom, paperWidth, scrollX } =
    useCanvas(!home && view === "editor" && editorTab === "body", immersive && !manual);
  const { chapters, flatSections, activeSec, blocksOf, currentBlock, dirty, saving, refreshing, trialBusy, trialRun, cancelTrial, changeCount,
    regrouping, groupDraft, setGroupDraft, groupMetric, groupKey, groupDisabled, blockLoading, resetEditor,
    addChapter, addSection, addBlock, renameNode, setChapterOverview, deleteChapter, deleteSection, deleteBlock, duplicateBlock, updateBlock,
    changeBlockShape, groupBlocks, setRowRatios, removeRowChild, ungroupRow,
    reorderChapters, reorderSections, moveBlockTo, transferBlock, applyDeliveryRoute, handleSave, handleRefreshPreview, handleGroupSave, handlePreviewMetric,
    undo, redo, canUndo, canRedo, nextUndo, nextRedo,
    pendingChanges, pendingTurns, currentTrial, undoableIds, undoAccepted, acceptChange, rejectChange, acceptTurn, rejectTurn, undoRound,
    locateSignal,
    proposeRename,
    proposeAddChapter, proposeAddSection, proposeDeleteChapter, proposeDeleteSection, proposeAddBlock,
    proposeMoveSection, proposeMoveBlock, proposeDuplicateBlock, proposeUpdateBlock,
    bodyDraft, recoverBody, nextTurn, draftContext, receipts: structureReceipts, getPending, setProposalTrace,
  } = useEditorStructure(source, selection, run, chatBusy, reportChat.conversation);

  const [overviewSelection,setOverviewSelection] = useState<{ profile:string; id:string }>();
  const overviewChapter = manual && !selected && overviewSelection?.profile === profile
    ? chapters.find(chapter => chapter.id === overviewSelection.id) : undefined;
  const canvasChapter = chapters.find(chapter => chapter.sections[0]?.id === activeSection);
  const overviewValues = previewMode === "real" && !previewStale ? preview?.overviewValues ?? {} : {};
  const openChapterOverview = (id: string) => {
    if (!manual || lockedDraft) return;
    const chapter = chapters.find(ch => ch.id === id);
    if (!chapter) return;
    setOverviewSelection({profile,id});
    setEditorTab("body");
    dispatch({type:"overview",id:chapter.sections[0]?.id ?? ""});
    scrollRef.current?.scrollTo({top:0});
    showPane("inspector");
  };
  const layout = paneLayout({ view, editorTab, rightPane, floatingChatOpen, manual, hasSection: Boolean(activeSec) });
  const { bodyView } = layout;
  useWorkspaceMotion(scrollRef, home, profile, view === "catalog" ? view : editorTab, activeSection, loading);
  const [editing, setEditing] = useState<string | null>(null);
  const [typing, setTyping] = useState<{ key: string; title: string }>();
  const [ledgerDraft, setLedgerDraft] = useState<typeof cleanDraft & { loading?: boolean; value?: Changes["ledgers"] }>(cleanDraft);
  const [fieldDraft, setFieldDraft] = useState<typeof cleanDraft & { value?: Changes["fields"] }>(cleanDraft);
  const ledgerSnapshot = useRef<LedgerDraftSnapshot>({ profile: "", status: "loading" });
  const ledgerSave = useRef<(revision?: string) => Promise<boolean>>(null);
  const fieldSave = useRef<(revision?: string) => Promise<boolean>>(null);
  const saveButton = useRef<HTMLButtonElement>(null);
  const unsaved = { body: dirty, ledgers: ledgerDraft.dirty, fields: fieldDraft.dirty };
  const { planReview, setPlanReview, unavailable } = usePlanReview(profile);
  const [metricModule, setMetricModule] = useState<string | null>(null);
  const [catalogAdd, setCatalogAdd] = useState<{ profile: string; module: string; section: string; existing: string }>();
  const [catalogBinding, setCatalogBinding] = useState<{ module: string; section: string }>();
  const [lastCatalogAdd, setLastCatalogAdd] = useState<{ profile: string; section: string; block: string }>();
  const [batchProfile,setBatchProfile]=useState("");
  const [editingMetric, setEditingMetric] = useState<string | null>(null);
  const { modules, status: moduleStatus, retry: retryModules, preload: preloadModules } = useModuleCatalog(
    !home && (editorTab === "ledgers" || view === "catalog" || layout.right === "picker" || layout.chatOpen ||
      Boolean(planReview?.open) || metricModule !== null),
  );
  const contextIssue = source.fieldsStatus === "error"
    ? { label: "指标和字段读取失败", retry: source.retryContext }
    : source.fieldsStatus === "loading" ? { label: "正在读取指标和字段…" } : null;
  const moduleIssue = moduleStatus === "error"
    ? { label: "模块目录加载失败", retry: retryModules }
    : moduleStatus === "loading" ? { label: "正在加载模块目录…" } : null;
  const candidateIssue = contextIssue ?? moduleIssue;
  const canvasLoadingLabel = regrouping ? "正在更新指标分组…"
    : mockPreview ? "正在读取示例预览…" : "正在读取报告结构…";

  // 只在台账或报告对话首次需要时挂载，之后保留草稿和 revision；换方案时重置。
  const [epoch, resetPages] = useState(0);
  const [metricScopeProfile, openMetricScopes] = useState("");
  const [seed, setSeed] = useState<Changes>({});
  const [useSaved, setUseSaved] = useState(false);
  useEffect(() => { if (!confirmOpen) setUseSaved(false); }, [confirmOpen]);
  const [ledgerProfile, setLedgerProfile] = useState("");
  const needsLedger = Boolean(profile && !home &&
    (editorTab === "ledgers" || (layout.chatOpen && !designing) || ledgerProposal));
  useEffect(() => { if (needsLedger) setLedgerProfile(profile); }, [needsLedger, profile]);
  const mountLedger = Boolean(profile && (needsLedger || ledgerProfile === profile));
  const showPlan = () => setPlanReview(cur => cur && { ...cur, open: true, restored: false });
  const livePlan = useRef(planReview);
  livePlan.current = planReview;
  const reviewing = planReview && !planReview.created ? planReview : null;
  const cardScope = useMemo(() => Array.from(crypto.getRandomValues(new Uint8Array(16)), n=>n.toString(16).padStart(2,"0")).join(""),
    [profile, chat.conversation, designing, reviewing?.plan, reviewing?.supplement, reviewing?.restored, reviewing?.invalid]);
  const planOption = useMemo(() => ({
    value: "plan",
    label: reviewing ? "继续设计 · " + reviewing.plan.name : "从零设计新报告",
  }), [reviewing]);

  const anyDirty = dirty || ledgerDraft.dirty || fieldDraft.dirty || !!reviewing;
  const [savingAll, setSavingAll] = useState(false);
  const [saveIncomplete, setSaveIncomplete] = useState<keyof typeof unsaved | null>(null);
  const saveLock = useRef(false);
  const incompleteDirty = saveIncomplete && unsaved[saveIncomplete];
  useEffect(() => {
    if (!incompleteDirty) setSaveIncomplete(null);
  }, [incompleteDirty]);
  const editingBusy = savingAll || saving || ledgerDraft.saving || fieldDraft.saving;
  const checkpointBody = useMemo(() => {
    if (!typing?.title || editing !== typing.key) return bodyDraft;
    const structure = bodyDraft?.structure;
    return {
      blocks: bodyDraft?.blocks ?? {}, receipts: bodyDraft?.receipts ?? [],
      structure: { ...structure, titles: { ...structure?.titles, [editing]: typing.title } },
    };
  }, [typing, editing, bodyDraft]);
  const recovery = useRecovery(profile, { body: checkpointBody, ledgers: ledgerDraft.value, fields: fieldDraft.value }, editingBusy);
  const parked = recovery.offered;
  const [recoveryReview, setRecoveryReview] = useState<{ profile: string; draft: RecoveryDraft }>();
  const reviewRecovery = () => {
    const draft = recovery.draftForReview();
    if (draft) setRecoveryReview({ profile, draft });
  };
  const [hiddenDraft, hideDraft] = useState(false);
  const lockedDraft = !!parked || recovery.state === "loading" || recovery.state === "conflict";
  const changedTabs = (Object.keys(unsaved) as Array<keyof typeof unsaved>).filter(key => unsaved[key]);
  const unsavedNames = changedTabs.map(key => tabNames[key]);
  const saveBlocked = editingBusy ? "保存中…"
    : fieldDraft.dirty && source.fieldsStatus !== "ready" ? "等待数据结构载入"
    : ledgerDraft.dirty && ledgerDraft.loading ? "等待台账载入"
    : changedTabs.length && lockedDraft ? "先核对草稿状态"
    : loading || refreshing || regrouping ? "正在读取方案"
    : !profile || source.loadError ? "方案不可用"
    : pendingChanges.length || ledgerProposal ? "请先处理待审提案"
    : chatBusy ? "等待本轮对话结束"
    : running && fieldDraft.dirty ? "报告生成后可保存字段"
    : "";
  const ledgerMoveBlocked = !!changedTabs.length || lockedDraft || !!saveBlocked || running;
  const ledgerMoveSaved = async (target: string) => {
    if (source.currentProfile.current !== target) return;
    invalidateRealPreview();
    source.retryContext();
    await recovery.refreshBase();
    if (source.currentProfile.current === target && !await source.refreshSavedStructure()) {
      throw new Error("工作表已迁入，请重新打开台账。");
    }
  };
  const saveFailed = !!saveIncomplete && !!incompleteDirty;
  const saveTitle = recovery.state === "conflict" ? "版本冲突，已阻止覆盖"
    : recovery.state === "failed" ? "草稿读写异常"
    : recovery.state === "loading" ? "正在检查草稿"
    : recovery.state === "pending" ? "正在同步草稿"
    : parked ? "当前显示正式版本，草稿单独保留" : editingBusy
    ? `正在保存${unsavedNames.length ? `：${unsavedNames.join("、")}` : ""}`
    : saveFailed
      ? `${tabNames[saveIncomplete!]}保存失败，当前修改仍保留`
      : changedTabs.length
        ? `保存${unsavedNames.join("、")}（Ctrl+S）`
        : "全部改动已保存";
  const saveLabel = editingBusy ? "保存中…" : saveFailed ? "失败重试" : changedTabs.length ? "保存修改" : "已保存";
  const [approval, setApproval] = useState<Approval | null>(null);
  const [approvalError, setApprovalError] = useState("");
  const [intent, setIntent] = useState<{ action: "generate" | "import" | "save"; conversation: string } | null>(null);
  const requested = intent?.conversation === chat.conversation ? intent.action : null;
  const [formalReview, setFormalReview] = useState<FormalProfileReview | null>(null);
  const formalPending = useRef<FormalProfileReview | null>(null);
  const formalLock = useRef(false);
  const [formalBusy, setFormalBusy] = useState(false);
  const [archiveOffer, setArchiveOffer] = useState<{ selection: ArchiveSelection; conversation: string } | null>(null);
  const [archiveToOpen, setArchiveToOpen] = useState<ArchiveSelection | null>(null);
  const formalScope = useRef({ profile, conversation: chat.conversation, blocked: false });
  formalScope.current = { profile, conversation: chat.conversation,
    blocked: !!changedTabs.length || !!pendingChanges.length || !!ledgerProposal || !!lockedDraft || editingBusy || running || loading };
  useEffect(() => {
    formalPending.current = null;
    setFormalReview(null);
    setArchiveOffer(null);
  }, [profile, chat.conversation]);
  useEffect(() => {
    if (archiveToOpen && archiveToOpen.profile !== profile) {
      setArchiveToOpen(null); closeArtifact();
    }
  }, [profile, archiveToOpen, closeArtifact]);
  const finishArchivePreview = () => { setArchiveToOpen(null); closeArtifact(); };
  const inspectFormal = async (item: FormalProfileReview) => {
    const valid = () => formalPending.current === item && formalScope.current.profile === item.profile
      && formalScope.current.conversation === item.conversation && !formalScope.current.blocked
      && recovery.savedRevision() === item.revision && source.currentProfile.current === item.profile;
    if (formalLock.current || !valid()) {
      message.info("方案、草稿或正式版本已变化，请核对后重新提出");
      return;
    }
    formalLock.current = true;
    setFormalBusy(true);
    let applied = false;
    try {
      const result = await confirmAction({ ...item.proposal, profile: item.profile, revision: item.revision }, valid);
      if (!result) { message.info("已拒绝，没有落盘"); return; }
      applied = true;
      if (source.currentProfile.current !== item.profile) return;
      if (item.proposal.kind === "rename-profile" && typeof result.title === "string") {
        const title = result.title;
        setPreview(current => current?.profile === item.profile ? { ...current, title } : current);
        source.retryList();
      } else {
        invalidateRealPreview();
        source.retryContext();
        await source.refreshSavedStructure();
      }
      await recovery.refreshBase();
      if (source.currentProfile.current === item.profile) message.success("已确认并保存");
    } catch (error) {
      if (source.currentProfile.current === item.profile) message.warning(applied
        ? "已保存，但当前页面未能刷新，请重新读取方案" : humanError(error));
    } finally {
      if (formalPending.current === item) { formalPending.current = null; setFormalReview(null); }
      formalLock.current = false;
      setFormalBusy(false);
    }
  };
  useEffect(() => {
    let active = true;
    let ticket: Approval | undefined;
    setApproval(null);
    setApprovalError("");
    if (!confirmOpen || runDelivery.kind !== "ordinary" || !runDetail || runDetail.name !== profile ||
        (!useSaved && (dirty || fieldDraft.dirty || ledgerDraft.dirty)) || savingAll) return;
    void prepare({ kind: "generate", profile, revision: runDetail.revision }).then(value => {
      if (!active) { void reject(value).catch(() => {}); return; }
      ticket = value;
      setApproval(value);
    }).catch(err => { if (active) setApprovalError(humanError(err)); });
    return () => {
      active = false;
      if (ticket && !consumed.current.has(ticket.ticket.id)) void reject(ticket).catch(() => {});
    };
  }, [confirmOpen, runDelivery.kind, runDetail, profile, dirty, fieldDraft.dirty, ledgerDraft.dirty, savingAll, useSaved]);
  const consumed = useRef(new Set<string>());
  const startApproved = async () => {
    if (runDelivery.kind!=="ordinary" || !approval || approval.ticket.profile !== profile || consumed.current.has(approval.ticket.id)) return;
    consumed.current.add(approval.ticket.id);
    await submitRun(async () => {
      const result = await execute(approval);
      if (typeof result.jobId !== "string") throw new Error("任务号缺失，请先查看历史报告");
      setTiming({ id: result.jobId, source: runSource });
      return result.jobId;
    });
  };
  const saveCurrent = async (andRun = false, explicit = false): Promise<boolean> => {
    if (saveLock.current) return false;
    if (saveBlocked) { message.info(saveBlocked); return false; }
    if (!changedTabs.length) {
      if (andRun) await startApproved();
      else if (parked) { hideDraft(false); message.info("正在预览正式版本，继续编辑后可保存草稿"); }
      else message.info("全部改动已保存");
      return true;
    }
    setSaveIncomplete(null);
    saveLock.current = true;
    setSavingAll(true);
    const live = () => source.currentProfile.current === profile;
    const saved: string[] = [];
    try {
      return await recovery.commit(async (checkpoint, latestRevision) => {
        for (const key of ["fields", "ledgers", "body"] as const) {
          if (!unsaved[key]) continue;
          if (!live()) return false;
          const revision = latestRevision();
          const ok = key === "fields" ? await fieldSave.current?.(revision)
            : key === "ledgers" ? await ledgerSave.current?.(revision)
            : await handleSave(explicit, revision);
          if (!live()) return false;
          if (!ok) {
            if (andRun) cancelConfirm();
            setView("editor");
            setEditorTab(key);
            setSaveIncomplete(key);
            const completed = saved.length ? `已保存${saved.join("、")}。` : "";
            message.warning(`${completed}请检查${tabNames[key]}，剩余操作已停止${andRun ? "，没有生成报告" : ""}。`);
            return false;
          }
          saved.push(tabNames[key]);
          await checkpoint(key);
        }
        recordVisit(profile, "save");
        if (andRun && live()) {
          setCheckAttempt(n => n + 1);
          message.info("已保存。请核对保存后的实际配置，再确认运行。");
        }
        return true;
      });
    } finally {
      saveLock.current = false;
      setSavingAll(false);
    }
  };
  const refreshPreview = !profile || loading || editingBusy || refreshing || regrouping || trialBusy ||
    Object.values(blockLoading).some(Boolean) ? undefined : () => handleRefreshPreview(true);
  const startChapter = () => {
    setEditorTab("body");
    setEditing("ch:" + addChapter());
  };
  const startSection = (chapterId: string) => {
    const id = addSection(chapterId);
    if (!id) return;
    setEditorTab("body");
    setEditing(`sec:${chapterId}:${id}`);
    dispatch({ type: "section", id });
  };

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (home || !(e.ctrlKey || e.metaKey) || e.altKey || e.isComposing || e.defaultPrevented) return;
      const key = e.key.toLowerCase();
      const el = document.activeElement as HTMLElement | null;
      const inDialog = Array.from(document.querySelectorAll('[role="dialog"]')).some(node => node.getClientRects().length > 0);
      if (key === "s" && !e.shiftKey) {
        e.preventDefault();
        if (inDialog) { message.info("请先完成当前弹窗中的编辑"); return; }
        if (e.repeat) return;
        if (editing && el?.classList.contains("outline-rename")) {
          el.blur();
          requestAnimationFrame(() => saveButton.current?.click());
        } else void saveCurrent();
        return;
      }
      if (key !== "z" || inDialog || el?.matches("input, textarea") || el?.isContentEditable) return;
      e.preventDefault();
      if (!bodyView) { message.info("编辑历史仅适用于正文，请切回正文后再试"); return; }
      if (editingBusy) { message.info("正在保存，请稍候"); return; }
      if (e.shiftKey) {
        if (canRedo) redo();
        else message.info("没有可以恢复的修改");
      } else if (canUndo) undo();
      else message.info("还没有修改正文");
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  });

  const warnOnExit = editingBusy || ((!!changedTabs.length || !!checkpointBody) && !recovery.safe) || !!pendingChanges.length || !!ledgerProposal || !!(reviewing && (unavailable || reviewing.open));
  useEffect(() => {
    if (!warnOnExit) return;
    const warn = (e: BeforeUnloadEvent) => { e.preventDefault(); e.returnValue = true; };
    window.addEventListener("beforeunload", warn);
    return () => window.removeEventListener("beforeunload", warn);
  }, [warnOnExit]);

  const located = useRef<typeof locateSignal>(null);
  React.useLayoutEffect(() => {
    if (!locateSignal || located.current === locateSignal || home || profile !== source.currentProfile.current) return;
    const { target, reverse } = locateSignal;
    const found = flatSections.some(({ section }) => section.id === target.sectionId);
    const sectionId = found ? target.sectionId : activeSec ? activeSection : flatSections[0]?.section.id;
    if (found && editorTab !== "body") setEditorTab("body");
    if (sectionId && sectionId !== activeSection) dispatch({ type: "section", id: sectionId });
    if ((found && editorTab !== "body") || (sectionId && sectionId !== activeSection)) return;
    located.current = locateSignal;
    let timer = 0;
    let locateFlash: HTMLElement | null = null;
    const frame = requestAnimationFrame(() => {
      const root = scrollRef.current;
      const body = root?.closest(".app-body");
      if (!root || !body || profile !== source.currentProfile.current) return;
      if (found) {
        if (root.querySelector<HTMLElement>(".canvas-zoom")?.dataset.section !== sectionId) return;
        const card = target.blockId && root.querySelector<HTMLElement>(
          `.report-sheet .block-card[data-sort-id="${CSS.escape(target.blockId)}"]`,
        );
        locateFlash = card && target.title ? card.querySelector<HTMLElement>(".block-subtitle") ?? card
          : card || root.querySelector<HTMLElement>(".canvas-title");
      } else {
        const chapter = target.chapterId && body.querySelector<HTMLElement>(
          `.outline-chapter-title[data-chapter="${CSS.escape(target.chapterId)}"]`,
        );
        locateFlash = (chapter && chapter.querySelector<HTMLElement>(".outline-title-text"))
          || body.querySelector<HTMLElement>(".outline-head");
      }
      if (!locateFlash) return;
      const box = locateFlash.getBoundingClientRect();
      const viewport = locateFlash.closest(".outline-scroll, .pane-center")?.getBoundingClientRect();
      if (viewport && (box.top < viewport.top || Math.min(box.bottom, box.top + 72) > viewport.bottom)) {
        locateFlash.scrollIntoView({ behavior: reducedMotion() ? "instant" : "smooth", block: "nearest" });
      }
      locateFlash.dataset.aiDirection = reverse ? "undo" : "apply";
      locateFlash.classList.add("locate-flash");
      timer = window.setTimeout(clear, 1600);
    });
    function clear() {
      if (locateFlash) {
        locateFlash.classList.remove("locate-flash");
        delete locateFlash.dataset.aiDirection;
      }
    }
    return () => {
      cancelAnimationFrame(frame);
      window.clearTimeout(timer);
      clear();
    };
  }, [locateSignal, activeSection, editorTab, profile, home, view]);

  const deliverySections = useRef(()=>flatSections.map(({section})=>({...section,blocks:blocksOf(section)})));
  deliverySections.current=()=>flatSections.map(({section})=>({...section,blocks:blocksOf(section)}));
  const locateDelivery = (location:DeliveryLocation) => {
    if(location.profile!==profile || profile!==source.currentProfile.current || changedTabs.length){
      message.warning("当前方案或未保存内容已变化，请保存后重新核对");
      return;
    }
    const anchor=deliveryAnchor(location,deliverySections.current());
    if(!anchor){message.warning("原句或依据已移动，请重新读取本期检查");return;}
    setDeliveryReturn(location);
    setDeliveryJump(location);
    cancelConfirm();
    closeArtifact();
    setView("editor");
    setEditorTab("body");
    setOverviewSelection(undefined);
    dispatch({type:"section",id:anchor.section});
  };
  useEffect(()=>{
    if(!deliveryJump || profile!==deliveryJump.profile || confirmOpen || artifactOpen || view!=="editor" || editorTab!=="body")return;
    const candidate=deliveryAnchor(deliveryJump,deliverySections.current());
    if(!candidate || candidate.section!==activeSection)return;
    let focused:HTMLElement|null=null;
    let tabIndex:string|null=null;
    let timer=0;
    let frame=0;
    let fading=false;
    const timeout=performance.now()+800;
    const paint=()=>{
        const blocker=Array.from(document.querySelectorAll<HTMLElement>('[role="dialog"][aria-modal="true"]'))
          .some(panel=>panel.getClientRects().length>0);
        if(blocker || !fading){
          fading=!blocker;
          if(performance.now()<timeout)frame=requestAnimationFrame(paint);
          return;
        }
        const area=scrollRef.current;
        if(!area || profile!==source.currentProfile.current || area.querySelector<HTMLElement>(".canvas-zoom")?.dataset.section!==candidate.section)return;
        const live=deliveryAnchor(deliveryJump,deliverySections.current());
        if(!live || live.outer!==candidate.outer){message.warning("画布已变化，请返回交付检查重新定位");return;}
        let target=area.querySelector<HTMLElement>(`.report-sheet .block-card[data-sort-id="${CSS.escape(blockId(live.outer))}"]`);
        for(const column of live.nested){
          const row:HTMLElement|null|undefined=target?.querySelector<HTMLElement>(".block-row-layout");
          target=row?.querySelector<HTMLElement>(`:scope > .block-row-cell[data-column="${column}"]`)??null;
        }
        focused=target?.querySelector<HTMLElement>(".template-text")??null;
        if(!focused){message.warning("画布未找到原句，请返回交付检查后重新核对");return;}
        if(!focused.hasAttribute("data-delivery-focus")){
          tabIndex=focused.getAttribute("tabindex");
          focused.setAttribute("tabindex","-1");
          focused.dataset.deliveryFocus="";
        }
        focused.focus({preventScroll:true});
        if(document.activeElement!==focused){
          if(performance.now()<timeout)frame=requestAnimationFrame(paint);
          return;
        }
        focused.scrollIntoView({block:"nearest",behavior:reducedMotion()?"instant":"smooth"});
        focused.classList.add("locate-flash");
        const text=focused.firstChild;
        if(live.quote && text instanceof Text && focused.childNodes.length===1){
          const at=text.data.indexOf(live.quote);
          if(at>=0 && at===text.data.lastIndexOf(live.quote)){
            const selected=document.createRange();
            selected.setStart(text,at);selected.setEnd(text,at+live.quote.length);
            const selection=window.getSelection();
            selection?.removeAllRanges();selection?.addRange(selected);
          }
        }
        timer=window.setTimeout(()=>focused?.classList.remove("locate-flash"),1600);
    };
    frame=requestAnimationFrame(paint);
    return ()=>{
      cancelAnimationFrame(frame);window.clearTimeout(timer);
      if(focused){
        delete focused.dataset.deliveryFocus;
        focused.classList.remove("locate-flash");
        if(tabIndex===null)focused.removeAttribute("tabindex");else focused.setAttribute("tabindex",tabIndex);
      }
    };
  },[deliveryJump,profile,confirmOpen,artifactOpen,view,editorTab,activeSection]);

  const route = (name: string) => {
    const url = new URL(window.location.href);
    if (name) url.searchParams.set("profile", name);
    else url.searchParams.delete("profile");
    window.history.replaceState(window.history.state, "", url);
  };

  const openProfile = (name: string) => {
    if (changedTabs.length && !recovery.safe) { message.warning("草稿未安全保存，暂不能切换"); return; }
    if (changedTabs.length && !recovery.park()) return;
    setSeed({});
    hideDraft(false);
    setHome(false);
    setView("editor");
    setManual(false);
    setSaveIncomplete(null);
    setEditorTab("body");
    setOutputSettingsSignal(0);
    closePanel();
    dispatch({ type: "chat", placement: "closed" });
    setIntent(null);
    setImportOpen(false);
    resetRunState();
    resetEditor();
    setEditing(null);
    setFieldDraft(cleanDraft);
    setLedgerDraft(cleanDraft);
    setLedgerProfile("");
    setLedgerProposal(null);
    storeDesign(profile, null);
    setPlanReview(null);
    setReference("auto");
    setCatalogReference("auto");
    setCatalogAdd(undefined);
    setCatalogBinding(undefined);
    setLastCatalogAdd(undefined);
    previousReference.current = "auto";
    designFromHome.current = false;
    if (name === profile) {
      reportChat.reset();
      designChat.reset();
    }
    switchProfile(name);
    route(name);
    return true;
  };
  const [linkedSourcesOpen,setLinkedSourcesOpen]=useState(false);
  const [materialOpen,setMaterialOpen]=useState(false);
  const [newProfileOpen, setNewProfileOpen] = useState(false);
  const [profileImportOpen, setProfileImportOpen] = useState(false);
  const [blankCopyProfile, setBlankCopyProfile] = useState("");
  const openCreatedProfile = (name: string) => {
    const open = () => {
      openProfile(name);
      setPlanReview((cur) => (cur ? { ...cur, open: false } : cur));
    };
    if (!reviewing && (!changedTabs.length || recovery.safe) && !ledgerProposal && !pendingChanges.length) {
      open();
      return;
    }
    Modal.confirm({
      title: `打开 ${name}？`,
      content: "切换方案会保留草稿并结束待审提案。原方案的磁盘内容不受影响。",
      okText: "打开",
      cancelText: "留在当前方案",
      onOk: open,
    });
  };
  const [importDialog, setImportDialog] = useState<{ file?: File } | null>(null);
  const importOpen = !!importDialog;
  const setImportOpen = (open: boolean, file?: File) => setImportDialog(open ? { file } : null);

  const [headerMenuOpen, setHeaderMenuOpen] = useState(false);
  const profileMenu = useRef<HTMLButtonElement | HTMLAnchorElement>(null);
  const profileTitle = profiles.find((p) => p.name === profile)?.description || preview?.title || profile;
  const [renameTitle, setRenameTitle] = useState<string>();

  const focusMode = immersive && bodyView && !manual && !home;
  const paneWidth = usePaneWidth(layout.expanded);
  const detachedChat = layout.chatOpen && floatingChatOpen;
  // A compact viewport still uses the existing right-aligned overlay when dragging is unavailable.
  const freeChat = detachedChat && paneWidth.canSideBySide && !focusMode;
  const dockedChatOverlay = layout.right === "chat" && (paneWidth.overlay || focusMode);
  useEffect(() => {
    if (!focusMode) return;
    const escape = (e: KeyboardEvent) => {
      if (e.key === "Escape" && !e.defaultPrevented && !layout.expanded && !layout.chatOpen &&
        !document.querySelector(".ant-modal-wrap:not([style*='display: none']), .ant-dropdown:not(.ant-dropdown-hidden)")) {
        setImmersive(false);
      }
    };
    window.addEventListener("keydown", escape);
    return () => window.removeEventListener("keydown", escape);
  }, [focusMode, layout.expanded, layout.chatOpen]);
  const showPane = (name: string) => {
    if (name === "chat") {
      if (!layout.chatOpen) {
        switchPane(paneWidth.canSideBySide && !focusMode && !preferFloatingChat, () =>
          dispatch({ type: "chat", placement: preferFloatingChat ? "floating" : "docked" }));
      } else if (detachedChat) {
        document.querySelector<HTMLTextAreaElement>("[data-chat-overlay] .chat-input")?.focus({ preventScroll: true });
      }
    } else if (layout.right !== name) {
      switchPane(paneWidth.canSideBySide, () => onRightTabChange(name));
    }
  };
  const hidePane = () => switchPane(paneWidth.canSideBySide, closePanel);

  const rightTabs = useMemo<RightPanelTab[]>(
    () => [
      ...(manual && view === "editor" ? [{
        key: "inspector",
        label: "属性",
        icon: <SettingOutlined style={{ fontSize: 11 }} />,
      }] : []),
      {
        key: "chat",
        label: "对话",
        icon: <MessageOutlined style={{ fontSize: 11 }} />,
      },
    ],
    [manual, view]
  );

  const toggleChatDock = () => switchPane(paneWidth.canSideBySide, () => {
    setPreferFloatingChat(!floatingChatOpen);
    dispatch({ type: "chat", placement: floatingChatOpen ? "docked" : "floating" });
  });

  const openCreator = (name = "") => {setCatalogBinding(undefined);setEditingMetric(null);setMetricModule(name)};
  const closeMetricCreator = () => {setCatalogBinding(undefined);setMetricModule(null);setEditingMetric(null)};
  const canEditMetric = (id: string) => typeof metricDefs[id]?.module === "string" &&
    !editingBusy && !running && !refreshing && !trialBusy && !lockedDraft && !chatBusy;
  const openMetricEditor = (id: string) => {
    if (!canEditMetric(id)) return;
    setEditingMetric(id);
    setMetricModule(String(metricDefs[id].module));
  };
  const applyDisplayPolicy = (policy?: DisplayPolicy) => {
    setPreview(current => current?.profile === profile ? {...current,numberDisplay:policy} : current);
    void recovery.refreshBase().catch(() => {});
  };
  const refreshCreatedMetric = async (_id: string, revision: MetricRevisionReceipt | null) => {
    try {
      const full = await fetchProfile(profile);
      if (source.currentProfile.current !== profile) return;
      applyProfileMetrics(full);
      if (!recovery.advanceMetricRevision(revision, full.revision)) {
        message.warning("指标已保存，未覆盖当前草稿。请先核对版本差异。");
      } else if (catalogBinding) {
        const configured = full.parts.metrics?.metrics;
        const definition = Array.isArray(configured) ? configured.find(metric => metric?.id === _id) : undefined;
        if (!definition || !bindCatalogMetric(catalogBinding.module, catalogBinding.section, _id, definition)) {
          message.warning("指标已保存，但未加到正文；可在模块库重新选用该配置。");
        }
      } else if (editingMetric && metricModule !== "source_cleaning") {
        const real = previewMode === "real";
        invalidateRealPreview();
        if (!(await handleRefreshPreview(real))) message.info("参数已保存，刷新真实数据后可核对所有引用");
      }
    } catch {
      if (source.currentProfile.current === profile) {
        recovery.advanceMetricRevision(null, "");
        message.warning("指标已保存，但未能核对正式版本，请保留并核对草稿。");
      }
    } finally {
      if (source.currentProfile.current === profile) closeMetricCreator();
    }
  };
  const catalogSections = useMemo(() => flatSections.map(({ section }) => ({
    ...section, blocks: blocksOf(section),
  })), [flatSections, blocksOf]);

  const catalogTargets = chapters.flatMap(chapter => chapter.sections
    .filter(section => section.renderer === "table_section")
    .map(section => ({ value: section.id, label: `${chapter.title} / ${section.title}` })));
  const catalogSavedBlocks = useMemo(() => preview?.profile === profile
    ? preview.chapters.flatMap(chapter => chapter.sections.flatMap(section => section.blocks)) : [], [preview, profile]);
  const catalogAddDisabled = !profile ? "请先打开一份报告" : candidateIssue?.label || saveBlocked ||
    (lockedDraft ? "请先继续或核对当前草稿" : running || trialBusy ? "当前任务结束后可添加"
      : !catalogTargets.length ? "请先在编辑器新建一个正文小节" : "");
  const catalogInstances = (name: string) =>
    Object.entries(metricDefs).filter(([, definition]) => definition.module === name)
      .map(([id, def]) => ({ value: id, label: String(def.title || id) }));
  const catalogCanCreate = (name: string) => {
    const schema = modules.find(m => m.name === name);
    return !!schema && usableModule(schema) && !sourceRestriction(schema, !!source.dataset);
  };
  const openCatalogAdd = (name: string) => {
    if (catalogAddDisabled) { message.info(catalogAddDisabled); return; }
    const choices = catalogInstances(name);
    setCatalogAdd({ profile, module: name, section: catalogTargets.length === 1 ? catalogTargets[0].value : "",
      existing: choices.length === 1 ? choices[0].value : "" });
  };
  const bindCatalogMetric = (name: string, sectionId: string, id: string, def = metricDefs[id]) => {
    const schema = modules.find(m => m.name === name);
    const target = catalogSections.find(sec => sec.id === sectionId && sec.renderer === "table_section");
    if (!target || !schema || !def || def.module !== name || source.currentProfile.current !== profile
      || catalogAddDisabled || sourceRestriction(schema, !!source.dataset)) return false;
    const forms = inferForms(schema);
    const type = name === "count_total" ? "fields" : !forms.includes("table") && schema.output_fields.includes("text") ? "summary" : "table";
    const config = initialConfig(type, null, def);
    if (name === "count_total") config.items = [{ key: "total", label: "总数", format: "int" }];
    const block = { type, metric: id, config: { ...config, title: config.title || aliasOf(name) || id }, data: null };
    addBlock(sectionId, block);
    setLastCatalogAdd({ profile, section: sectionId, block: blockId(block) });
    return true;
  };
  const catalogAddedSection = lastCatalogAdd?.profile === profile
    ? catalogSections.find(sec => sec.id === lastCatalogAdd.section) : undefined;
  const catalogAddedIndex = catalogAddedSection && lastCatalogAdd
    ? catalogAddedSection.blocks.findIndex(b => blockId(b) === lastCatalogAdd.block) : -1;

  const locateMetricUse = (section: Section, index: number, edit = false) => switchWorkspace(workspace, "editor", () => {
    setView("editor");
    setEditorTab("body");
    setOverviewSelection(undefined);
    if (index < 0) dispatch({type:"section", id:section.id});
    else selectBlock(section.id, index);
    if (edit) {
      setReference("auto");
      setManual(true);
      onRightTabChange("inspector");
    }
    requestAnimationFrame(() => {
      if (index < 0) scrollRef.current?.scrollTo({top:0});
      else if (section.blocks[index]) scrollRef.current?.querySelector<HTMLElement>(`[data-sort-id="${blockId(section.blocks[index])}"]`)
        ?.scrollIntoView({block:"nearest", behavior:reducedMotion() ? "instant" : "smooth"});
    });
  });
  const metricImpact = editingMetric ? collectMetricUses(editingMetric,metricDefs,catalogSections) : undefined;

  const hasContent = catalogSections.some(sec => sec.blocks.length > 0);
  useEffect(() => {
    if (loading || !profile || preview?.profile !== profile) return;
    if (runJob?.status === "done") setGuide("");
    else if (!hasContent) setGuide(profile);
  }, [loading, profile, preview?.profile, hasContent, runJob?.status]);

  const hasSamples = catalogSections.some(sec => sec.blocks.some(b => b.sample === true));
  const { dataLabel, dataAction, dataNote, samplePage, mixed, canvasSource } = previewStatus({
    previewMode, previewError, previewStale, lastRealSuccessAt, refreshing, progress: source.previewProgress, refreshFeedback, hasSamples, hasRealPreview,
  });
  const fetchedAt = preview?.profile === profile ? lastRealSuccessAt : null;
  const dataTitle = [dataNote, previewError, `最近成功取数：${fetchedAtLabel(fetchedAt)}`].filter(Boolean).join(" · ");
  const needBlockRefs = layout.chatOpen || chatBusy;
  const describeBlock = (sec: NonNullable<typeof activeSec>, block: Block, idx: number) => ({
    value: blockId(block), sec, block, idx,
    title: String(block.config?.title || "").trim(),
    label: `${sec.section.title || "未命名小节"} · 第${idx + 1}块（${blockNames[block.type] || "内容块"}）${block.config?.title || ""}`,
  });
  const blockRefs = useMemo(() => !needBlockRefs ? [] : flatSections.flatMap((sec) =>
    blocksOf(sec.section).map((block, idx) => describeBlock(sec, block, idx))), [needBlockRefs, flatSections, blocksOf]);
  // The chip and outgoing request share the live selection, not an index rebuilt when a tab mounts.
  const autoBlock = selected && currentBlock && activeSec?.section.id === selected.sectionId
    ? describeBlock(activeSec, currentBlock, selected.idx) : undefined;
  const evidenceChoice = useMemo<ScopeItem | undefined>(() => focusedEvidence?.profile === profile && focusedEvidence.conversation === chat.conversation
    ? {kind:"metric",value:"order-evidence",name:focusedEvidence.label,detail:"只读 · 已核证据",
       label:"数字依据 · "+focusedEvidence.label} : undefined, [focusedEvidence, profile, chat.conversation]);
  const scopeItems = useMemo<ScopeItem[]>(() => {
    if (!layout.chatOpen) return [];
    const uses = new Map<string, (typeof blockRefs)[number]>();
    for (const item of blockRefs) {
      const id = item.block.metric;
      if (id && (!uses.has(id) || item.sec === activeSec)) uses.set(id, item);
    }
    return [
      ...flatSections.map(({ chapter, section }) => ({
        kind: "section" as const, value: "section:" + section.id,
        name: section.title || "未命名小节", detail: `${chapter} · ${section.id}`,
        label: `小节 · ${chapter} · ${section.title || section.id}`,
      })),
      ...blockRefs.map(({ value, label, title, sec, idx, block }) => ({
        kind: "block" as const, value, label, name: title || blockNames[block.type] || "内容块",
        detail: [sec.chapter, sec.section.title, `第${idx + 1}块`, block.metric].filter(Boolean).join(" · "),
      })),
      ...profileMetrics.map(({ id, module }) => {
        const title = metricDefs[id]?.title;
        const use = uses.get(id);
        const name = typeof title === "string" && title.trim() ? title.trim()
          : use?.title || descriptions[module ?? ""] || aliasOf(module ?? "") || id;
        return {
          kind: "metric" as const, value: "metric:" + id, name, label: `指标 · ${name} · ${id}`,
          detail: [use?.sec.section.title, id].filter(Boolean).join(" · "),
        };
      }),
      ...modules.map(({ name: id }) => {
        const name = descriptions[id] || aliasOf(id) || id;
        return { kind: "module" as const, value: "module:" + id, name, detail: id, label: `模块 · ${name} · ${id}` };
      }),
    ].filter(item => !catalogChat || item.kind === "module" || item.kind === "metric");
  }, [layout.chatOpen, catalogChat, flatSections, activeSec, blockRefs, profileMetrics, metricDefs, modules]);
  const autoLabel = catalogChat ? "模块库 · 当前方案" : autoBlock ? `聚焦选中块 · ${autoBlock.label}`
    : activeSec ? `当前小节 · ${activeSec.section.title || "未命名小节"}` : "当前报告结构";
  const refOptions = useMemo(() => chatReferences(!catalogChat && evidenceChoice ? [evidenceChoice, ...scopeItems] : scopeItems, [
    { value: "auto", label: autoLabel }, { value: "none", label: "不关注当前选区" }, ...(!catalogChat ? [planOption] : []),
  ]), [scopeItems, evidenceChoice, autoLabel, planOption, catalogChat]);
  const resolveReference = refOptions.resolve;
  const liveBlocks = useRef(blockRefs);
  liveBlocks.current = blockRefs;
  const changeReference = (value: string) => {
    if (catalogChat) setCatalogReference(value);
    else setReference(value);
  };
  const focusBlock = (index: number) => {
    if (!activeSec || (designing && designChat.busy) || (!manual && window.getSelection()?.isCollapsed === false)) return;
    setReference("auto");
    const select = () => selectBlock(activeSec.section.id, index);
    if (manual && !layout.expanded) switchPane(paneWidth.canSideBySide, select);
    else select();
  };
  const quoteCatalog = (value: string, starter?: string) => {
    if (designing && designChat.busy) return;
    if (starter && !chat.draft.current.text.trim()) {
      setChatDraftSeed(current => ({ text: starter, nonce: current.nonce + 1 }));
    }
    if (value !== "plan" && catalogChat) {
      setCatalogReference(value);
      showPane("chat");
      return;
    }
    switchWorkspace(workspace, "editor", () => {
      setReference(value);
      setHome(false);
      setView("editor");
      setEditorTab("body");
      showPane("chat");
    });
  };

  const continuePlan = () => {
    if (reviewing?.restored || reviewing?.supplement || reviewing?.invalid) {
      showPlan();
      return;
    }
    if (chatBusy) return;
    if (!designing) {
      previousReference.current = reference;
      designFromHome.current = home;
    }
    setPlanReview(cur => cur && { ...cur, open: false });
    quoteCatalog("plan");
  };

  const leaveDesign = () => {
    if (designChat.busy) return;
    setReference(previousReference.current);
    if (!profile || designFromHome.current) {
      if (!profile) closeChat();
      designFromHome.current = false;
      switchWorkspace(workspace, "home", () => setHome(true));
      route("");
    }
  };
  const quotedTrial = !catalogChat && currentTrial && autoBlock && (reference === "auto" || reference === autoBlock.value)
    ? currentTrial : null;
  const selectionSection = activeSec;
  const evidenceVersion=previewMode==="real"&&!previewStale&&preview?.profile===profile ? preview.dataset?.version : undefined;
  const openOrderEvidence=typeof evidenceVersion==="number"&&/^history_[a-f0-9]{16}$/.test(profile)&&!lockedDraft
    ? (target:OrderAnchor,origin:HTMLElement) => {
      evidenceRequest.current?.abort();
      const controller=new AbortController();
      evidenceRequest.current=controller;
      const requested=profile;
      void fetchProfile(requested).then(detail=>resolveArchiveDelivery(detail,requested,controller.signal)).then(draft=>{
        if(controller.signal.aborted||source.currentProfile.current!==requested)return;
        if(!draft){message.info("这份报告没有绑定已核归档依据");return;}
        evidenceOrigin.current=origin;
        const value={session:{draft,profile:requested,datasetVersion:evidenceVersion},target};
        if(!target.choose)previousEvidence.current=value;
        setReadingEvidence(value);
      }).catch(error=>{if(!controller.signal.aborted)message.info(humanError(error));});
    } : null;
  const backFromEvidence=()=>{
    setReadingEvidence(undefined);
    window.requestAnimationFrame(()=>evidenceOrigin.current?.focus({preventScroll:true}));
  };
  const askAboutEvidence=(focus:EvidenceFocus)=>{
    if(!readingEvidence||designing)return;
    evidenceRequest.current?.abort();
    const controller=new AbortController();
    evidenceRequest.current=controller;
    const conversation=chat.conversation;
    const requested=readingEvidence.session.profile;
    void orderEvidenceToken(focus,conversation,controller.signal).then(token=>{
      if(controller.signal.aborted||source.currentProfile.current!==requested)return;
      previousEvidence.current={session:readingEvidence.session,target:{month:focus.month,store:focus.store,label:focus.label}};
      setFocusedEvidence({profile:requested,conversation,label:focus.label,token});
      setReference("order-evidence");setReadingEvidence(undefined);showPane("chat");
    }).catch(error=>{if(!controller.signal.aborted)message.info(humanError(error));});
  };
  const handleChatSend = (text: string, target = chatReference, resuming = false, trialId?: string, attachment?: ChatImageTurn, designAnswer?: DesignAnswer) => {
    if (target==="order-evidence") {
      if (attachment?.images.length) return false;
      if(chatBusy||loading||saving||designing)return false;
      if(focusedEvidence?.profile!==profile||focusedEvidence.conversation!==chat.conversation){
        message.info("数字依据引用已变化，请重新选取");return false;
      }
      void chat.send(text,profile,{orderEvidenceToken:focusedEvidence.token},()=>false,
        "数字依据 · "+focusedEvidence.label,"order-evidence");
      return true;
    }
    if (lockedDraft && target !== "plan") { hideDraft(false); message.info("先处理草稿，再用 AI 修改报告"); return false; }
    if (chatBusy || saving || loading || (target === "plan") !== designing) return false;
    if (target === "plan") {
      if (reviewing?.restored) {
        message.info("请先核对上次暂存的设计，继续发送时才会引用它。");
        showPlan();
        return false;
      }
      if (reviewing?.supplement || reviewing?.invalid) {
        message.info(reviewing.supplement ? "请先审阅上一轮补充内容" : "请先修正方案中的 JSON 错误");
        setPlanReview(cur => cur && { ...cur, open: true });
        return false;
      }
      const base = reviewing?.plan;
      const requestDraft = draftContext().draftId;
      let delivered = false;
      const context = { ...(base ? { planMode: "extend", profilePlan: base } : { planMode: "new" }),
        uiCards: { v: 1, scope: cardScope }, ...(designAnswer ? { designAnswer } : {}) };
      void chat.send(text, "", context, (op, trace) => {
        if (delivered || source.currentProfile.current !== profile || draftContext().draftId !== requestDraft ||
          livePlan.current?.plan !== planReview?.plan || livePlan.current?.created !== planReview?.created ||
          livePlan.current?.invalid || livePlan.current?.supplement) {
          return { refusal: "方案在本轮对话中已变化，已保留最新修改。请根据当前方案重新补充。" };
        }
        if (op.kind !== "profilePlan" || !op.plan?.name || (base && base.name !== op.plan.name)) {
          return { refusal: "返回内容与本次方案设计目标不符，未修改当前方案。" };
        }
        delivered = true;
        if (trace) {
          const proposalId = `plan-${trace.turnId.slice(0, 12)}`;
          planTrace.current = { trace, proposalId, stepId: op.stepId };
          traceEvent({ trace, event: "proposal_pending", proposalId, stepId: op.stepId, outcome: "plan" });
        }
        const plan = op.plan;
        const summary = op.summary ?? "";
        if (base) {
          setPlanReview(cur => cur && cur.plan === base && !cur.created && !cur.invalid
            ? { ...cur, supplement: { plan, summary }, open: true } : cur);
        } else {
          setPlanReview({ plan, summary, open: true, touched: false, created: null });
        }
        return undefined;
      }, planOption.label, "plan", attachment);
      setReference("plan");
      return true;
    }
    const refTarget = resolveReference(target);
    if (!refTarget) { message.info("引用已失效，请重选后再发送"); return false; }
    const ruleHint=!resuming&&profile ? rankingSuggestion(text,Boolean(attachment?.images.length)) : null;
    const ruleSource = ruleHint?.kind === "ranking" ? {conversation:chat.conversation,
      marker:Array.from(crypto.getRandomValues(new Uint8Array(16)),n=>n.toString(16).padStart(2,"0")).join("")} : undefined;
    if(ruleHint?.kind==="needs_scope")message.info("你想让新店退出正式排名，还是把订单从统计里剔除？没有确认前不启用规则。");
    if(ruleHint?.kind==="ranking")message.info({duration:10,content:<span>
      <span>可以先看看这个榜单门槛的实际影响，未启用规则。</span>
      <Button size="small" onClick={()=>{
        if(source.currentProfile.current===profile){setRuleSeed({...ruleHint,source:ruleSource});setRuleProfile(profile);}
      }}>查看待确认业务规则</Button>
    </span>});
    const pinned = blockRefs.find(item => item.value === target);
    const selected = target === "auto" ? (catalogChat ? undefined : autoBlock) : pinned;
    const activeSec = selected?.sec ?? (target === "auto"
      ? (catalogChat ? undefined : selectionSection)
      : flatSections.find(({ section }) => "section:" + section.id === target));
    const currentBlock = selected?.block;
    const requestDraft = draftContext().draftId;
    const formalRevision = formalScope.current.blocked ? "" : recovery.savedRevision();
    const context: Record<string, unknown> = { profile, uiCards: { v: 1, scope: cardScope },
      ...(ruleSource ? {ruleSourceMarker:ruleSource.marker} : {}) };
    if (ledgerSnapshot.current.profile === profile) {
      context.ledgerSnapshot = { ...ledgerSnapshot.current };
    }
    if (target.startsWith("module:")) context.moduleReference = target.slice(7);
    if (target.startsWith("metric:")) context.metricReference = target.slice(7);
    if (activeSec) {
      context.sectionId = activeSec.section.id;
      context.sectionTitle = activeSec.section.title;
      context.sectionRenderer = (activeSec.section as any).renderer ?? null;
      context.sectionBlockCount = blocksOf(activeSec.section).length;
    }
    if (currentBlock) {
      context.blockType = currentBlock.type;
      if (currentBlock.metric) context.blockMetric = currentBlock.metric;
      if (currentBlock.config) context.blockConfig = currentBlock.config;
      if (selected && activeSec) {
        context.blockIndex = selected.idx + 1;
        context.blockIndexTotal = blocksOf(activeSec.section).length;
      }
    }
    if (trialId) {
      if (quotedTrial?.id !== trialId || target !== reference || quotedTrial.metric !== currentBlock?.metric) {
        message.info("试跑引用已失效，请重新试跑");
        return false;
      }
      context.trialId = trialId;
    }
    context.metricCount = profileMetrics.length;
    context.draftChapters = chapters.map((ch) => ({
      id: String(ch.id),
      title: ch.title ?? "",
      sections: (ch.sections ?? []).map((s) => ({
        id: String(s.id),
        title: s.title ?? "",
        blocks: (blocksOf(s) ?? []).map((b, i) => {
          const t = (b.config as { title?: string } | undefined)?.title;
          return {
            no: i + 1,
            type: b.type,
            ...(b.metric ? { metric: b.metric } : {}),
            ...(t ? { title: t } : {}),
          };
        }),
      })),
    }));
    const liveChapters = chapters.map(ch => ({
      ...ch,
      sections: (ch.sections ?? []).map(sec => ({ ...sec, blocks: blocksOf(sec) })),
    }));
    const binding = makeShortEdit(
      profile,
      requestDraft,
      liveChapters,
      profileMetrics,
      blockId,
      selected ? { sectionId: String(selected.sec.section.id), idx: selected.idx, identity: selected.value } : null,
    );
    if (selected && !binding.selected) {
      message.info("这一轮没有带上选区，请重新选择要引用的块。");
      return false;
    }
    nextTurn();
    if (!catalogChat) context.shortEdit = binding;
    context.draftDirty = dirty;
    const stepByOp = new Map<string, string>();
    for (const msg of chat.messages) {
      for (const step of msg.steps ?? []) {
        if (step.operationId) stepByOp.set(step.operationId, step.stepId);
      }
    }
    const receipts = relevantReceipts(structureReceipts, stepByOp, activeSec?.section.id, selected?.idx);
    context.draftReceipts = receipts.slice(-RECEIPT_CONTEXT_MAX);
    const applyDraftOp = (op: DraftOp, trace?: ChatTrace): string | undefined => {
      setProposalTrace(trace, op.stepId);
      if (source.currentProfile.current !== profile || draftContext().draftId !== requestDraft) {
        return "草稿已切换（方案或草稿版本变了），这条提案没有落到当前草稿上";
      }
      if (op.kind === "profilePlan") {
        if (!op.plan || typeof op.plan.name !== "string" || !op.plan.name.trim()) {
          return "方案草稿缺少名称，未提交";
        }
        if (livePlan.current && !livePlan.current.created) {
          return "已有待审方案，已保留内容。请从方案窗口点击「让 AI 继续补充」。";
        }
        const plan = op.plan.title === op.plan.name ? { ...op.plan, title: "" } : op.plan;
        setPlanReview({ plan, summary: op.summary ?? "", open: true, touched: false, created: null });
        return;
      }
      switch (op.kind) {
        case "formalProfile": {
          if (!/^[a-f0-9]{64}$/.test(formalRevision) || formalScope.current.blocked
              || recovery.savedRevision() !== formalRevision) return "当前方案有未保存改动或版本不明，未提交正式变更";
          if (formalPending.current) return "已有一项正式变更等待核对，未覆盖";
          if (!op.change || !["rename-profile", "edit-field"].includes(op.change.kind)) return "无法识别正式变更";
          const item = { proposal: op.change, profile, conversation: chat.conversation, revision: formalRevision };
          formalPending.current = item;
          setFormalReview(item);
          return;
        }
        case "archiveSelection": {
          const chosen = op.selection;
          if (!chosen || chosen.profile !== profile || !chosen.filename || !chosen.archive ||
              !/^[a-f0-9]{64}$/.test(chosen.version)) return "成品身份与当前方案不符，没有打开";
          setArchiveOffer({ selection: chosen, conversation: chat.conversation });
          return;
        }
        case "operation":
          if (!["import", "generate", "save"].includes(op.action)) return "无法识别这项操作";
          setIntent({ action: op.action, conversation: chat.conversation });
          return;
        case "renameNode":
          if (!op.key || typeof op.title !== "string") {
            return "改标题缺少目标节点或标题文本，未提交";
          }
          return proposeRename(op.key, op.title, op.summary);
        case "addChapter":
          if (!op.title) {
            return "新增章节缺少标题，未提交";
          }
          return proposeAddChapter(op.title, op.summary, resuming);
        case "addSection":
          if (!op.chapterId || !op.title) {
            return "新增小节缺少所属章节或标题，未提交";
          }
          return proposeAddSection(op.chapterId, op.title, op.summary, resuming);
        case "deleteChapter":
          if (!op.chapterId) {
            return "删除章节缺少章节 id，未提交";
          }
          return proposeDeleteChapter(op.chapterId);
        case "deleteSection":
          if (!op.chapterId || !op.sectionId) {
            return "删除小节缺少章节或小节 id，未提交";
          }
          return proposeDeleteSection(op.chapterId, op.sectionId);
        case "addBlock":
          if (!op.sectionId) {
            return "添加块缺少目标小节，未提交";
          }
          return proposeAddBlock(op.sectionId, op.metric ?? "", {
            type: op.blockType,
            title: op.title,
            summary: op.summary,
            position: op.position != null ? Number(op.position) : undefined,
          });
        case "moveSection":
          if (!op.chapterId || !op.sectionId) {
            return "移动小节缺少章节或小节 id，未提交";
          }
          return proposeMoveSection(op.chapterId, op.sectionId, Number(op.position ?? 0), op.summary);
        case "moveBlock":
          if (!op.sectionId) {
            return "移动块缺少目标小节，未提交";
          }
          return proposeMoveBlock(op.sectionId, Number(op.blockIndex ?? 0), Number(op.position ?? 0), op.summary);
        case "duplicateBlock":
          if (!op.sectionId) {
            return "复制块缺少目标小节，未提交";
          }
          return proposeDuplicateBlock(op.sectionId, Number(op.blockIndex ?? 0), op.summary);
        case "updateBlock": {
          if (!op.sectionId) {
            return "修改块缺少目标小节，未提交";
          }
          const original = liveChapters.flatMap(c => c.sections)
            .find(sec => sec.id === op.sectionId)?.blocks[Number(op.blockIndex) - 1];
          if (!original) return "发送时未找到目标块，请重新引用后再修改";
          return proposeUpdateBlock(
            op.sectionId,
            Number(op.blockIndex ?? 0),
            { ...(op.metric ? { metric: op.metric } : {}), ...(op.patch ?? {}) },
            original,
            op.summary,
          );
        }
        case "ledgerProposal":
          if (!op.ledgerKey) {
            return "台账建议缺少台账标识，未提交";
          }
          if (liveLedgerProposal.current) {
            return "已有一份待审台账建议，已保留。请先应用或拒绝，再重新生成。";
          }
          const proposal = {
            ledgerKey: op.ledgerKey,
            config: op.config ?? {},
            isNew: op.isNew !== false,
            summary: op.summary,
            ...(typeof op.baseText === "string" ? { baseText: op.baseText } : {}),
            ...(typeof op.baseRevision === "string" ? { baseRevision: op.baseRevision } : {}),
            ...(op.stepId ? { stepId: op.stepId } : {}),
            ...(trace ? { trace } : {}),
            draftId: draftContext().draftId,
          };
          liveLedgerProposal.current = proposal;
          setLedgerProposal(proposal);
          setEditorTab("ledgers");
          return;
        default:
          console.warn("未处理的草稿动作", op);
      }
    };
    const label = target === "auto" ? refTarget.label
      : target === "none" ? "本轮不引用选区"
      : "明确引用" + refTarget.label;
    const instruction = catalogChat || target.startsWith("module:") ? "（仅咨询模块，不修改任何指标实例或草稿）" : "";
    const originalTarget = selected?.value ?? (activeSec ? "section:" + activeSec.section.id : "none");
    void chat.send(text, profile, context, (op, trace) => {
      if (catalogChat || target.startsWith("module:")) return false;
      if (pinned && "blockIndex" in op) {
        const live = liveBlocks.current.find((item) => item.value === pinned.value);
        if (!live || live.sec.section.id !== op.sectionId || live.idx + 1 !== op.blockIndex ||
            live.idx !== pinned.idx || live.sec.section.id !== pinned.sec.section.id) {
          return false;
        }
      }
      return submitProposal(op, getPending, value => applyDraftOp(value, trace));
    }, label + instruction, target === "auto" ? originalTarget : target, attachment);
    if (!catalogChat) setReference("auto");
    return true;
  };

  const openNewProfile = () => {
    setBlankCopyProfile("");
    // 手动点「新建」不该带上上一次 AI 留下的设计
    if (!reviewing && (!changedTabs.length || recovery.safe) && !ledgerProposal && !pendingChanges.length && !chatBusy) {
      setNewProfileOpen(true);
      return;
    }
    Modal.confirm({
      title: "新建方案？",
      content: "创建成功后会切换方案，保留草稿，结束待审提案，并结束当前对话。",
      okText: "继续新建",
      cancelText: "返回编辑",
      onCancel: () => { if (home) changeProfile(profile); },
      onOk: () => setNewProfileOpen(true),
    });
  };

  const handleProfileCreated = (name: string, file?: File) => {
    setNewProfileOpen(false);
    setGuide(name);
    message.success(`已创建方案 ${name}`);
    fetchProfiles().then(({ profiles }) => setProfiles(profiles)).catch(() => message.warning("未能刷新方案列表"));
    openProfile(name);
    if (file) {
      setImportOpen(true, file);
    }
  };

  const applyTemplateMode = (next: boolean, inspect?: { sectionId: string; index: number }) => switchTemplateMode(next, () => {
    setEditing(null);
    setOutputSettingsSignal(0);
    if (next && inspect) {
      setReference("auto");
      selectBlock(inspect.sectionId, inspect.index);
      onRightTabChange("inspector");
      requestAnimationFrame(() => {
        document.querySelector<HTMLElement>(
          '.right-panel:has(.inspector-body[role="region"]) .right-panel-tab[aria-selected="true"]',
        )?.focus({ preventScroll: true });
      });
    } else if (next && layout.expanded && !layout.chatOpen) showPane("chat");
    else if (!layout.expanded && rightPane !== "inspector-empty") closePanel();
    setImmersive(false);
    setManual(next);
  });
  const pendingReview = !!(pendingChanges.length || ledgerProposal || chatBusy);
  const [transfer, setTransfer] = useState<{ profile: string; source: string; initial: string[] }>();
  const [deliveryRoute, setDeliveryRoute] = useState<{ profile: string; initial: string }>();
  const transferTargets = () => chapters.flatMap(chapter => chapter.sections
    .filter(section => section.renderer === "table_section")
    .map(section => ({ label: chapter.title + " / " + section.title, value: section.id,
      blocks: blocksOf(section).map((block, index) => ({
        id: blockId(block),
        label: "第 " + (index + 1) + " 块 · " + String(block.config.title || blockNames[block.type] || "内容块"),
        ledger: routedLedgerSheets(block).length > 0,
      })),
    })));
  const canTransfer = manual && !editingBusy && !lockedDraft && !pendingReview && !loading
    && !refreshing && !trialBusy && !running;

  const leaveDraft = (abandon = false) => {
    resetPages(n => n + 1);
    setSeed({});
    setFieldDraft(cleanDraft);
    setLedgerDraft(cleanDraft);
    setSaveIncomplete(null);
    setEditing(null);
    resetEditor(abandon);
    setEditorTab("body");
    setManual(false);
    closePanel();
    dispatch({ type: "chat", placement: "closed" });
    hideDraft(false);
  };
  const keepDraft = () => {
    if (pendingReview) { message.info("先结束对话并处理待审提案"); return false; }
    if (!recovery.safe || !recovery.park()) { message.error("草稿还未写入，暂不能退出"); return false; }
    leaveDraft();
    return true;
  };
  const goHome = () => {
    if (home) return;
    setHomeAction(undefined);
    setAwaitingExample(false);
    setHeaderMenuOpen(false);
    void switchWorkspace(workspace, "home", () => {
      setHome(true);
      route("");
    }).then(source.retryList);
  };
  const goCatalog = (target = "") => {
    if (workspace === "catalog" && !target) return;
    setAwaitingExample(false);
    preloadModules();
    switchWorkspace(workspace, "catalog", () => {
      setCatalogTarget(current => ({ name: target, request: current.request + 1 }));
      setView("catalog");
      setHome(false);
      route(profile);
    });
  };
  const discard = () => Modal.confirm({
    title: "放弃未保存的修改？",
    content: "恢复到最近一次正式保存的版本。已保存的内容、对话和历史报告不受影响。此操作无法撤销。",
    okText: "放弃修改", okButtonProps: { danger: true }, cancelText: "保留草稿",
    onOk: () => {
      if (!recovery.discard()) { message.error("草稿状态已变化，重新打开报告核对"); return; }
      leaveDraft(true);
      message.info("已放弃未保存的修改");
    },
  });
  const resume = (edit = true) => {
    if (!parked || loading || recovery.stale || recovery.state === "conflict") return;
    const { body, fields, ledgers } = parked.changes;
    resetPages(n => n + 1);
    setSeed({ fields, ledgers });
    if (body) recoverBody(body);
    if (fields) setFieldDraft({ ...cleanDraft, dirty: true, value: fields });
    if (ledgers) {
      setLedgerProfile(profile);
      setLedgerDraft({ ...cleanDraft, dirty: true, loading: true, value: ledgers });
    }
    setEditorTab(body ? "body" : fields ? "fields" : "ledgers");
    recovery.resume();
    if (edit) applyTemplateMode(true);
  };
  const [finishOpen, setFinishOpen] = useState(false);
  const toggleTemplate = () => {
    if (parked) { hideDraft(false); resume(); return; }
    if (!manual) { applyTemplateMode(true); return; }
    if (editingBusy) return;
    if (!changedTabs.length) { applyTemplateMode(false); return; }
    setFinishOpen(true);
  };
  const draftTime = parked?.at || recovery.at;
  const hasDraft = !!draftTime || !!changedTabs.length || !!parked;
  const statusText = recovery.state === "conflict" ? "版本冲突"
    : recovery.state === "failed" ? "草稿异常"
    : recovery.state === "loading" ? "检查草稿中"
    : recovery.state === "pending" ? (hasDraft ? "有草稿 · 同步中" : "同步中…")
    : hasDraft ? "有草稿" : "已保存";
  const statusIcon = recovery.state === "pending" || recovery.state === "loading" ? <LoadingOutlined />
    : recovery.state === "conflict" || recovery.state === "failed" ? <ExclamationCircleOutlined /> : null;
  const statusRows = parked ? Object.keys(parked.changes) as (keyof Changes)[] : changedTabs;
  const draftInfo = statusRows.map(k => tabNames[k]).join("、");
  const saveState = !hasDraft ? (
    <span className="save-state" role="status">{statusIcon}{statusText}</span>
  ) : <Popover arrow={false} trigger="click" placement="bottomRight" content={<div className="draft-info">
    <strong>{statusText}</strong>
    {draftTime > 0 && <div>{new Date(draftTime).toLocaleString()} · {draftInfo}</div>}
    {recovery.lastSaved && <div>最近正式保存 {recovery.lastSaved}</div>}
    {draftTime > 0 && <div>草稿尚未生成，不会替换正式版本。</div>}
    {parked && <Button size="small" onClick={() => hideDraft(false)}>查看草稿提示</Button>}
  </div>}>
    <button type="button" aria-label={statusText} className={`save-state recovery-state${draftTime ? " has-draft" : ""}`}>
      {statusIcon}
      <span role="status">{statusText}</span>
    </button>
  </Popover>;

  const changeProfile = (next: string, action?: HomeAction) => {
    if (editingBusy || refreshing || regrouping || trialBusy) {
      if (action) message.info("请等当前操作结束后再试");
      return;
    }
    const follow = () => setHomeAction(action ? { profile: next, action } : undefined);
    if (next === profile) {
      follow();
      goEditor();
      return;
    }
    const switchToProfile = () => switchWorkspace(workspace, "editor", () => {
      if (openProfile(next)) follow();
    });
    if (!reviewing && (!changedTabs.length || recovery.safe) && !ledgerProposal && !pendingChanges.length && !chatBusy) {
      switchToProfile();
      return;
    }
    Modal.confirm({
      title: "切换方案？",
      content: "切换后会保留草稿，结束待审提案，并结束当前对话。",
      okText: "确认切换",
      cancelText: "继续编辑",
      onCancel: () => { if (home) changeProfile(profile); },
      onOk: switchToProfile,
    });
  };

  const goEditor = () => {
    if (workspace === "editor") return;
    if (profile) {
      switchWorkspace(workspace, "editor", () => {
        setHome(false);
        setView("editor");
        route(profile);
      });
      return;
    }
    if (source.listStatus === "loading") {
      setAwaitingExample(true);
      return;
    }
    const sample = firstExample(profiles, shelf.current.search);
    if (sample) changeProfile(sample);
    else if (source.listStatus === "error") {
      source.retryList();
      message.warning("报告列表读取失败，正在重新读取。");
    } else message.info("暂无示例报告，请先选择一份报告。");
  };
  const guideAction = (action: OnboardingAction, name?: string, configured?: boolean) => {
    if (!name) {
      if (action === "catalog") goCatalog();
      else openNewProfile();
      return;
    }
    if (action === "source" && configured === false) { setSettingsOpen(true); return; }
    changeProfile(name, action);
  };
  const confirmRestart = (onOk: () => void | Promise<void>) => Modal.confirm({
    title: "重新开始生成？",
    content: "将放弃本次断点并重新取数，已有成品不变。",
    okText: "重新开始", cancelText: "保留断点", onOk,
  });
  const recoverFromHome = (job: ReportJob, mode: "continue" | "restart") => {
    const open = () => changeProfile(job.profile, { job: job.id, mode });
    if (mode === "restart") confirmRestart(open);
    else open();
  };
  useEffect(() => {
    if (!homeAction || workspace !== "editor" || homeAction.profile !== profile || loading) return;
    const { action } = homeAction;
    if (typeof action !== "string") {
      if (!runJob && !lostJobId && !runError) return;
      setHomeAction(undefined);
      if (runJob?.profile !== profile || runJob.id !== action.job || runJob.status !== "interrupted") {
        message.info("任务状态已变化，请核对当前进度");
      } else if (action.mode === "restart") {
        void chooseResume(restartRun);
      } else if (runJob.canResume) {
        void chooseResume(continueRun);
      } else {
        reopenRun();
      }
      return;
    }
    if ((action === "draft" && recovery.state === "loading") || (action === "import" && source.fieldsStatus === "loading")) return;
    setHomeAction(undefined);
    if (action === "draft") {
      if (parked) resume();
      else if (!manual && !lockedDraft && recovery.state !== "failed") applyTemplateMode(true);
    } else if (action === "source") setSourceInfoProfile(profile);
    else if (action === "import") {
      if (source.fieldsStatus === "error") message.warning("无法核对此方案的导入配置，请重新打开报告");
      else if (source.sourceReadOnly) setSourceInfoProfile(profile);
      else if (fieldDraft.dirty) message.info("请先保存字段再导入");
      else setImportOpen(true);
    } else if (action === "catalog") goCatalog();
    else handleRun();
  }, [homeAction, workspace, profile, loading, runJob, lostJobId, runError, recovery.state, source.fieldsStatus]);

  useEffect(() => {
    if (!awaitingExample || source.listStatus === "loading") return;
    setAwaitingExample(false);
    if (workspace !== "editor" && !profile) goEditor();
  }, [awaitingExample, source.listStatus, workspace, profile]);

  return (
    <NumberDisplayContext.Provider value={preview?.numberDisplay ?? undefined}>
    <div className="app-shell" data-mode={manual ? "edit" : "read"} inert={regrouping}>
      <header className="app-header">
        <button type="button" className="brand" aria-label="DAT 首页" onClick={goHome}>
          <Wordmark />
        </button>
        <nav className="nav-links" aria-label="工作区">
          <button className={"nav-link" + (home ? " active" : "")}
            aria-current={home ? "page" : undefined} onClick={goHome}>我的报告</button>
          <button
            aria-current={workspace === "editor" ? "page" : undefined}
            className={"nav-link" + (workspace === "editor" ? " active" : "")}
            onClick={goEditor} aria-busy={awaitingExample}
          >
            编辑器
          </button>
          <button
            aria-current={workspace === "catalog" ? "page" : undefined}
            className={"nav-link" + (workspace === "catalog" ? " active" : "")}
            onPointerEnter={preloadModules} onFocus={preloadModules} onClick={() => goCatalog()}
          >
            模块库
          </button>
        </nav>

        {!home && (profile || view === "editor") && <>
          <span className="nav-divider" aria-hidden="true" />
          <div className="header-document" role="group" aria-label="方案上下文">
            {view === "editor" ? (<>
          <Select
            variant="borderless"
            value={profile || undefined}
            placeholder="选择报告"
            className="profile-switch"
            aria-label="切换报告"
            classNames={{ popup: { root: "profile-list" } }}
            popupMatchSelectWidth={354}
            virtual={false}
            listHeight={324}
            optionRender={({ data }) => <span className="profile-choice">
              <FileTextOutlined />
              <span>{data.value.startsWith("mock_") ? data.title.replace(/（虚构）$/, "") : data.title}</span>
              {data.value === profile && <CheckOutlined />}
            </span>}
            menuItemSelectedIcon={null}
            showSearch={{ optionFilterProp: "label" }}
            notFoundContent="未找到匹配的方案"
            options={profiles.map(({ name, description }) => ({
              value: name, title: description || name, label: description && description !== name ? `${description}（${name}）` : name,
            }))}
            labelRender={() => profileTitle}
            disabled={editingBusy || refreshing || regrouping || trialBusy}
            onChange={name => changeProfile(name)}
          />
            <Dropdown
              trigger={["click"]}
              autoFocus
              classNames={{ root: "data-source-menu" }}
              menu={{
                onKeyDown: e => {
                  if (e.key === "Escape") dataButton.current?.focus({ preventScroll: true });
                },
                onClick: ({ key }) => {
                  if (key !== "import") requestAnimationFrame(() => {
                    if (document.activeElement?.closest(".data-source-menu") || document.activeElement === document.body) {
                      dataButton.current?.focus({ preventScroll: true });
                    }
                  });
                },
                selectedKeys: [mockPreview ? "sample" : "real"],
                items: [
                  { key: "source-info", label: "查看数据来源与范围", icon: <DatabaseOutlined />,
                    disabled: !profile || loading, onClick: () => setSourceInfoProfile(profile) },
                  { key: "import", label: source.sourceReadOnly ? "只读索引不可导入" : fieldDraft.dirty ? "请先保存字段再导入" : "导入数据",
                    icon: <CloudUploadOutlined />,
                    disabled: !profile || editingBusy || refreshing || loading || fieldDraft.dirty || source.sourceReadOnly,
                    onClick: () => setImportOpen(true) },
                  ...(source.dataset ? [{key:"linked",icon:<LinkOutlined />,label:"数据源与辅助字典",onClick:()=>setLinkedSourcesOpen(true)}] : []),
                  {key:"auxiliary-evidence",icon:<PaperClipOutlined />,label:"同方案辅助资料",disabled:!profile||loading,onClick:()=>setMaterialOpen(true)},
                  { key: "refresh", label: dataAction,
                    icon: <ReloadOutlined />, title: "只更新画布数据，不生成报告文件",
                    disabled: !bodyView || !profile || loading || refreshing || editingBusy || regrouping || !refreshPreview,
                    onClick: () => refreshPreview?.() },
                  { key: "reuse", icon: <HistoryOutlined />, label: "载入上次取数结果",
                    title: "仅核对数据版本并载入匹配的结果，不重新计算指标。",
                    disabled: !bodyView || !refreshPreview,
                    onClick: () => void handleRefreshPreview(true, true) },
                  { type: "divider" },
                  { type: "group", label: "画布预览来源" },
                  { key: "real", label: <span className="data-source-option"><span>真实数据</span>{!mockPreview && <CheckOutlined />}</span>,
                    disabled: !profile || loading || refreshing || editingBusy || regrouping,
                    onClick: () => setMockPreview(false) },
                  { key: "sample", label: <span className="data-source-option"><span>示例数据</span>{mockPreview && <CheckOutlined />}</span>,
                    disabled: !profile || loading || refreshing || editingBusy || regrouping,
                    onClick: () => setMockPreview(true) },
                  ...(fetchedAt || previewError || refreshing || previewStale || mixed || previewMode === "fallback" ? [
                    { type: "divider" as const },
                    { key: "note", disabled: true, label: (
                      <div className="data-source-note">
                        {fetchedAt && <span>最近取数 · {fetchedAtLabel(fetchedAt)}</span>}
                        {(previewError || refreshing || previewStale || mixed || previewMode === "fallback") && <span>{dataNote}</span>}
                        {previewError && <span className="data-source-error">{previewError}</span>}
                      </div>
                    ) },
                  ] : []),
                ],
              }}
            >
              <Button ref={dataButton} className="toolbar-btn data-source-trigger" size="small" aria-haspopup="menu"
                disabled={!profile || loading || editingBusy || regrouping}
                aria-description={dataTitle} aria-label={`数据来源 · ${dataLabel}`}
                data-state={refreshing ? "loading" : previewError || previewMode === "fallback" ? "error" :
                  previewMode === "mock" ? "mock" : previewStale ? "stale" : samplePage || mixed ? "example" : previewMode}
                icon={refreshing ? <LoadingOutlined /> : previewError || previewStale ? <ExclamationCircleOutlined /> : undefined}>
                <span aria-live="polite"><span key={dataLabel}>{dataLabel}</span></span> <DownOutlined />
              </Button>
            </Dropdown>
            </>) : <span className="context-name" title={profileTitle}>{profileTitle}</span>}
            {profile && saveState}
            {view === "editor" && (
          <Dropdown trigger={["click"]} open={headerMenuOpen} onOpenChange={setHeaderMenuOpen}
            classNames={{ root: "document-menu" }} menu={{ items: [
            { key: "design", label: reviewing ? "继续设计待审报告" : "AI 设计新报告", icon: <MessageOutlined />,
              disabled: loading || editingBusy || chatBusy, onClick: continuePlan },
            { key: "create", label: "新建或复制方案", icon: <PlusSquareOutlined />,
              disabled: editingBusy || refreshing || regrouping || trialBusy || loading, onClick: openNewProfile },
            { key: "import", label: "导入已有方案", icon: <PlusSquareOutlined />,
              disabled: editingBusy || refreshing || regrouping || trialBusy || loading, onClick: () => setProfileImportOpen(true) },
            { key: "rename", label: "修改方案显示名", icon: <EditOutlined />,
              disabled: !profile || editingBusy || refreshing || loading, onClick: () => setRenameTitle(profileTitle) },
            ...(manual ? [{ type: "divider" as const },
            { key: "metric", label: "新建指标", icon: <PlusSquareOutlined />,
              disabled: !profile || loading || editingBusy || running, onClick: () => openCreator() }] : []),
            { type: "divider" },
            ...(!manual && bodyView ? [{ key: "focus", label: focusMode ? "退出沉浸阅读" : "沉浸阅读",
              icon: focusMode ? <FullscreenExitOutlined /> : <FullscreenOutlined />, onClick: () => setImmersive(!focusMode) }] : []),
            { key: "refresh", label: "重新取数", icon: <ReloadOutlined />,
              title: "重新取数，保留未保存的编辑，不生成报告文件",
              disabled: !bodyView || refreshing || !refreshPreview, onClick: () => refreshPreview?.() },
            { type: "divider" },
            { key: "back", icon: <UndoOutlined />, label: "撤销", extra: "Ctrl+Z", title: nextUndo?.summary,
              disabled: !bodyView || !canUndo || editingBusy, onClick: undo },
            { key: "forward", icon: <RedoOutlined />, label: "重做", extra: "Ctrl+Shift+Z", title: nextRedo?.summary,
              disabled: !bodyView || !canRedo || editingBusy, onClick: redo },
            { type: "divider" },
            { key: "business-rules", label: "业务规则", icon: <SettingOutlined />,
              disabled: !profile || loading || editingBusy || lockedDraft, onClick: () => {setRuleSeed(undefined);setRuleProfile(profile);} },
            { key: "metric-scope", label: "核对和切换统计口径", icon: <FileSearchOutlined />,
              disabled: !profile || loading || ledgerMoveBlocked,
              onClick: () => openMetricScopes(profile) },
            { key: "latest", label: "查看上次成品", icon: <EyeOutlined />,
              disabled: loading || !profile, onClick: () => showArtifact(null) },
            { key: "history", label: "历史报告", icon: <HistoryOutlined />,
              disabled: loading || !profile, onClick: () => setHistoryOpen(true) },
          ] }}>
            <Button ref={profileMenu} type="text" className="toolbar-btn header-menu more-menu" size="small"
              disabled={loading} aria-haspopup="menu" aria-expanded={headerMenuOpen} aria-label="方案与更多操作" icon={<EllipsisOutlined />} />
          </Dropdown>
            )}
          </div>
        </>}
        {workspace === "editor" && <div className="toolbar-actions" role="group" aria-label="编辑器操作">
          <div className="toolbar-cluster">
            {focusMode && <Button className="toolbar-btn is-active" icon={<FullscreenExitOutlined />}
              onClick={() => setImmersive(false)}>退出沉浸</Button>}
            <Button className="toolbar-btn report-run" size="small"
              disabled={!profile || running || editingBusy || loading || refreshing || regrouping}
              onClick={handleRun}>{returnToDelivery ? "返回交付检查" : "生成报告"}</Button>
            {runJob?.status === "done" && <Tooltip title={`上次生成 ${runJob.outputs.length} 个文件 · 回看结果`}>
              <Button className="toolbar-btn recent-result" aria-label="回看结果" type="text"
                icon={<HistoryOutlined />} onClick={reopenRun}>{runJob.outputs.length}</Button>
            </Tooltip>}
          </div>
          <span className="toolbar-separator" aria-hidden="true" />
          <div className="toolbar-cluster">
            {!!changedTabs.length && !editingBusy &&
              <Button className="toolbar-btn" size="small" type="text" disabled={pendingReview} onClick={discard}>放弃修改</Button>}
            {editingBusy || saveFailed || changedTabs.length ? (
              <Tooltip title={saveBlocked || saveTitle}>
                <Button ref={saveButton}
                  className={`toolbar-btn save-action ${editingBusy ? "is-saving" : saveFailed ? "is-error" : "is-dirty"}`}
                  size="small" disabled={!!saveBlocked}
                  icon={editingBusy ? <LoadingOutlined /> : saveFailed ? <ExclamationCircleOutlined /> : undefined}
                  onClick={() => void saveCurrent()}>
                  {saveLabel}
                </Button>
              </Tooltip>
            ) : null}
            <Button className={`toolbar-btn template-switch${manual ? " is-active" : ""}`} size="small"
              aria-pressed={manual} disabled={editingBusy || loading || (lockedDraft && !parked)} onClick={toggleTemplate}>
              {manual ? "完成编辑" : "编辑模板"}
            </Button>
          </div>
        </div>}
        {!home && <div className="toolbar-assistant">
            <Button ref={chatButton} className={`toolbar-btn chat-switch${layout.chatOpen ? " is-active" : ""}`} size="small"
              aria-expanded={layout.chatOpen}
              onKeyDown={e => { if (e.key === "Escape" && layout.chatOpen) closeChat(); }}
              onClick={() => layout.chatOpen ? closeChat() : showPane("chat")}>
              AI 对话{chatBusy && <span className="chat-busy-dot" aria-hidden="true" />}
            </Button>
        </div>}
      </header>
      {(running || runError || recovered || lostJobId || runJob?.status === "cancelled" || !home && runJob?.status === "interrupted") && (
        <div className="report-status" role="status">
          {running ? <>
            {runJob ? <RunProgress key={runJob.id} job={runJob} history={historyTiming} compact /> : <span>正在提交报告</span>}
            <Button size="small" type="link" onClick={reopenRun}>查看进度</Button>
            {runJob?.canCancel && <Button size="small" danger onClick={askStop}>停止本次生成</Button>}
          </> : runError ? <>
            <span>上次生成中断，尚未确认结果</span>
            <Button size="small" type="link" onClick={reopenRun}>查看原因</Button>
            <Button size="small" onClick={resetRunState}>知道了</Button>
          </> : runJob?.status === "interrupted" ? <>
            <span>{interruptionText(runJob)}{!runJob.canResume && "，无法从断点继续"}</span>
            {runJob.canResume && <Button size="small" type="link" disabled={resumeBusy}
              onClick={() => void chooseResume(continueRun)}>继续生成</Button>}
            <Button size="small" disabled={resumeBusy} onClick={() => confirmRestart(() => chooseResume(restartRun))}>重新开始</Button>
            <Button size="small" type="text" onClick={reopenRun}>查看断点</Button>
          </> : runJob?.status === "cancelled" ? <>
            <span>本次生成已停止，未发布新成品</span>
            <Button size="small" type="link" onClick={reopenRun}>查看记录</Button>
            <Button size="small" onClick={resetRunState}>知道了</Button>
          </> : recovered ? <>
            <span>{recovered.status === "error" ? "上次生成失败" : recovered.status === "cancelled" ? "上次生成已停止" :
              `上次生成了 ${recovered.outputs} 个文件${recovered.findingGaps ? `，${recovered.findingGaps} 处核心发现未生成` : ""}`}</span>
            {recovered.status === "done" &&
              <Button size="small" type="link" onClick={() => { showArtifact(recovered.id); dismissRecovered(); }}>查看结果</Button>}
            <Button size="small" onClick={dismissRecovered}>知道了</Button>
          </> : <>
            <span>找不到上次运行的记录，已生成的文件可能仍在历史报告里。</span>
            <Button size="small" type="link" onClick={() => { ackLost(); setHistoryOpen(true); }}>打开历史报告</Button>
            <Button size="small" onClick={ackLost}>知道了</Button>
          </>}
        </div>
      )}

      <React.Activity mode={home ? "visible" : "hidden"}>
        <ReportsHome visible={home} memory={shelf} profiles={profiles} current={profile} status={source.listStatus}
          currentDraft={hasDraft}
          unsaved={anyDirty || !!pendingChanges.length || !!ledgerProposal || chatBusy}
          currentJob={runJob} resumeBusy={resumeBusy} onRecover={recoverFromHome} onGuide={guideAction}
          onOpen={(name, draft) => changeProfile(name, draft ? "draft" : undefined)} onNew={openNewProfile} onRetry={source.retryList}
          onImport={() => setProfileImportOpen(true)}
          onSettings={() => setSettingsOpen(true)}
          onDesign={() => {
            if (chatBusy) { message.info("请先等本轮对话结束"); return; }
            designFromHome.current = true;
            route(profile); continuePlan();
          }} />
      </React.Activity>
      <div style={{ display: home ? "none" : "contents" }}>
      <Modal open={finishOpen} title="如何处理本次修改？" width={500}
        onCancel={() => setFinishOpen(false)} footer={<div className="draft-actions">
          <Button type="text" danger disabled={pendingReview || editingBusy}
            onClick={() => { setFinishOpen(false); discard(); }}>放弃修改</Button>
          <Button disabled={pendingReview || editingBusy || !recovery.safe}
            onClick={() => { if (keepDraft()) setFinishOpen(false); }}>保留草稿并退出</Button>
          <Button type="primary" loading={editingBusy} disabled={!!saveBlocked}
            onClick={async () => { setFinishOpen(false); if (await saveCurrent()) applyTemplateMode(false); }}>保存并完成</Button>
        </div>}>
        {pendingReview ? "先结束对话并处理待审提案。" : recovery.safe
          ? draftInfo + "已在本机保留。退出后显示正式版本，可随时继续编辑。"
          : "草稿尚未安全写入，先保存修改。"}
      </Modal>
      {profile && view === "editor" && (recovery.state === "conflict" || recovery.state === "failed") &&
        <div className="draft-strip" role="alert">
          {recovery.state === "conflict" ? "草稿或正式版本已变化，已阻止覆盖。"
            : recovery.safe ? "草稿仅保存在此浏览器，服务同步失败。" : "草稿读写失败，暂勿关闭页面。"}
          {recovery.state === "conflict" && recovery.hasRecoveryDraft &&
            <Button size="small" onClick={reviewRecovery}>只读核对差异</Button>}
          {recovery.hasRecoveryDraft && <Button size="small" onClick={recovery.download}>导出草稿</Button>}
          {recovery.state === "conflict" && !anyDirty && !pendingReview &&
            <Button size="small" onClick={() => window.location.reload()}>重新读取</Button>}
          {recovery.state === "failed" && <Button size="small" onClick={recovery.retry}>重试</Button>}
        </div>}
      {parked && !hiddenDraft && view === "editor" && recovery.state !== "conflict" &&
        <div className="draft-strip" role="status">
          <span><strong>正在预览正式版本</strong>　{new Date(parked.at).toLocaleString()} · {draftInfo}有草稿
          {recovery.stale && " · 正式版本已变化，已阻止覆盖"}</span>
          {recovery.stale && <Button size="small" onClick={reviewRecovery}>只读核对差异</Button>}
          {recovery.stale && <Button size="small" onClick={recovery.download}>导出草稿</Button>}
          <Button size="small" type="link" disabled={loading || recovery.stale} onClick={() => resume()}>继续编辑</Button>
          {parked.changes.body && !parked.changes.fields && !parked.changes.ledgers &&
            <Button size="small" type="text" disabled={loading || recovery.stale} onClick={() => resume(false)}>预览草稿</Button>}
          <Button size="small" type="text" disabled={pendingReview} onClick={discard}>放弃草稿</Button>
          <Button size="small" type="text" aria-label="收起草稿提示" onClick={() => hideDraft(true)}>收起</Button>
        </div>}
      {recoveryReview?.profile === profile &&
        <RecoveryConflictModal profile={profile} draft={recoveryReview.draft} onClose={() => setRecoveryReview(undefined)} />}
      {saveIncomplete && incompleteDirty && (
        <div className="report-status" role="status">
          <span>{tabNames[saveIncomplete]}尚未保存，草稿已保留。</span>
          <Button size="small" type="link" onClick={() => void saveCurrent()}>重试保存</Button>
          <Button size="small" type="text" onClick={() => setSaveIncomplete(null)}>收起</Button>
        </div>
      )}
      {refreshing && <div className="report-status trial-status">
        <span>{source.previewProgress?.message || "正在读取画布数据"}</span>
        <Button size="small" onClick={source.cancelRefresh}>取消取数</Button>
      </div>}
      {trialRun && <TrialStatus key={trialRun.key} profile={profile} trial={trialRun} cancel={cancelTrial} />}
      <OperationRecovery displayedJob={runJob?.status === "done" ? runJob.id : recovered?.id} profile={profile} onHistory={() => setHistoryOpen(true)} />
      {loading && <span className="sr-only" role="status">{canvasLoadingLabel}</span>}
      <div
        className="app-body"
        inert={loading || editingBusy}
        data-pane-overlay={paneWidth.overlay || dockedChatOverlay ? "" : undefined}
        data-focus-mode={focusMode ? "" : undefined}
        data-sample-page={samplePage ? "" : undefined}
        data-read-edge={layout.right === "inspector-empty" ? "" : undefined}
        style={{
          "--right-pane-w": `${paneWidth.width}px`,
          "--chat-overlay-w": `${paneWidth.openWidth}px`,
          "--outline-width": `${paneWidth.outlineWidth}px`,
        } as React.CSSProperties}
      >
        {bodyView && !manual && !home && <ReadingTools root={scrollRef} key={activeSection}
          onQuote={designing || chatBusy ? undefined : (id, text) => {
            const idx = activeSec ? blocksOf(activeSec.section).findIndex(b => blockId(b) === id) : -1;
            if (!activeSec || idx < 0) return;
            selectBlock(activeSec.section.id, idx);
            setReference(id);
            const prefix = chat.draft.current.text;
            setChatDraftSeed(cur => ({ text: `${prefix}${prefix ? "\n" : ""}「${text}」`, nonce: cur.nonce + 1 }));
            showPane("chat");
          }} />}
        {view === "catalog" && (
          <Catalog initialModule={catalogTarget.name} selectionRequest={catalogTarget.request} local={!!source.dataset} onQuote={quoteCatalog} modules={modules} profile={profile} definitions={metricDefs}
            status={moduleStatus} onRetry={retryModules} fields={fields}
            title={profileTitle} sections={catalogSections} savedBlocks={catalogSavedBlocks}
            onAdd={openCatalogAdd} addDisabled={catalogAddDisabled}
            onEditMetric={openMetricEditor} onLocate={locateMetricUse}>
            {catalogAddedSection && catalogAddedIndex >= 0 && <Alert type="success" showIcon
              message={`已添加到「${catalogAddedSection.title}」${dirty ? "的草稿，保存后生效" : ""}`}
              action={<Button size="small" onClick={() => locateMetricUse(catalogAddedSection, catalogAddedIndex, true)}>前往编辑</Button>} />}
          </Catalog>
        )}
        <div style={{ display: view === "editor" ? "contents" : "none" }}>
        <Outline key={profile} manual={manual} ledgerPending={!!ledgerProposal}
          onOpenHistory={() => setHistoryOpen(true)}
          chapters={chapters}
          activeSection={activeSection}
          onSelect={(id) => {
            setOverviewSelection(undefined);
            setEditorTab("body");
            dispatch({ type: "section", id });
            scrollRef.current?.scrollTo({ top: 0, behavior: id === activeSection && !reducedMotion() ? "smooth" : "instant" });
          }}
          onEditOverview={openChapterOverview}
          countBlocks={sec => blocksOf(sec).length}
          editing={editing}
          onTyping={(key, title) => setTyping({ key, title })}
          onEdit={key => { setTyping(undefined); setEditing(key); }}
          unsaved={unsaved}
          onReorderChapters={reorderChapters}
          onReorderSections={reorderSections}
          onRenameNode={renameNode}
          onDeleteChapter={deleteChapter}
          onDeleteSection={deleteSection}
          onAddChapter={startChapter}
          onAddSection={startSection}
          editorTab={editorTab}
          onEditorTab={(next) => {
            if (next !== editorTab && unsaved[editorTab]) {
              message.info(`${tabNames[editorTab]}有未保存的改动，切回后可继续编辑`);
            }
            setEditorTab(next);
          }}
          outputSettings={<OutputSettings key={profile} profile={profile}
            disabled={lockedDraft || loading || refreshing || saving || running || !!changedTabs.length}
            pendingChanges={!!changedTabs.length}
            onSaved={display => {
              if (display) applyDisplayPolicy(display.policy);
              else { void recovery.refreshBase().catch(() => {}); void handleRefreshPreview(); }
            }} openSignal={outputSettingsSignal} />}
          onOpenSettings={() => setSettingsOpen(true)}
        />

        <div className="pane-center" ref={scrollRef} data-report-canvas={bodyView ? "" : undefined} data-scroll-x={bodyView && scrollX ? "" : undefined} role="region" tabIndex={0} aria-label="报告工作区">
          {!layout.chatOpen && !chatBusy && chat.messages[chat.messages.length - 1]?.status === "stopped" && (
            <div className="plan-banner" role="status">
              <b>有未完成的对话任务</b>
              <Button size="small" onClick={() => showPane("chat")}>查看并继续</Button>
            </div>
          )}
          {!profile && !loading && !planReview && (
            <div className="plan-banner" role="region" aria-label="从零开始">
              <b>还没有方案</b>
              <span>用一句话描述报告和统计口径，审阅方案后再创建。</span>
              <Button type="primary" size="small" disabled={chatBusy} onClick={continuePlan}>AI 设计新报告</Button>
            </div>
          )}
          {planReview && (
            <div className={"plan-banner" + (planReview.created ? " is-created" : "")} role="region" aria-label="待审新方案草稿">
              <b>{planReview.created ? `已创建 ${planReview.created}` : `待审新方案：${planReview.plan.name}`}</b>
              <span className="plan-banner-meta">
                {planReview.created
                  ? "当前方案的草稿没有动"
                  : `${planReview.plan.fields?.length ?? 0} 字段 · ${planReview.plan.metrics?.length ?? 0} 指标`}
              </span>
              {!planReview.created && <span className="plan-banner-meta">
                {unavailable ? "暂存不可用，请勿刷新" : planReview.restored ? "上次暂存 · 未创建" : "刷新可恢复 · 暂存 24 小时，关闭标签页清除"}
              </span>}
              <span className="plan-banner-actions">
                <Button size="small" onClick={showPlan}>
                  {planReview.restored ? "恢复并审阅" : planReview.supplement ? "审阅补充" : "查看方案"}
                </Button>
                <Button size="small" onClick={() => {
                  if (planReview.created) setPlanReview(null);
                  else if (!planReview.touched) {
                    if (planTrace.current) traceEvent({ ...planTrace.current, event: "proposal_rejected", outcome: "user_reject" });
                    setPlanReview(null);
                  } else Modal.confirm({
                    title: "放弃手动修改过的方案？", okText: "放弃方案", cancelText: "保留",
                    onOk: () => {
                      if (planTrace.current) traceEvent({ ...planTrace.current, event: "proposal_rejected", outcome: "user_reject" });
                      setPlanReview(null);
                    },
                  });
                }}>{planReview.created ? "收起提示" : "放弃方案"}</Button>
                {planReview.created && (
                  <Button size="small" type="primary" onClick={() => openCreatedProfile(planReview.created!)}>
                    打开方案
                  </Button>
                )}
              </span>
            </div>
          )}
          {planReview?.supplement && (
            <PlanSupplement current={planReview.plan} proposed={planReview.supplement.plan} open={planReview.open}
              onClose={() => setPlanReview(cur => cur && { ...cur, open: false })}
              onAccept={() => {
                if (planTrace.current) traceEvent({ ...planTrace.current, event: "proposal_accepted" });
                setPlanReview(cur => cur?.supplement ? {
                  ...cur, ...cur.supplement, supplement: undefined, touched: true, open: true,
                } : cur);
              }}
              onReject={() => {
                if (planTrace.current) traceEvent({ ...planTrace.current, event: "proposal_rejected", outcome: "user_reject" });
                setPlanReview(cur => cur && { ...cur, supplement: undefined, open: true });
              }}
            />
          )}
          {planReview && (
            <ProfilePlanReview
              key={profile}
              plan={planReview.plan}
              summary={planReview.summary}
              open={planReview.open && !planReview.supplement}
              onContinue={continuePlan}
              waiting={chatBusy}
              created={planReview.created}
              profiles={profiles}
              modules={modules}
              initialErrors={planReview.invalid}
              onChange={(plan, invalid) => setPlanReview(cur => cur && { ...cur, plan, invalid, touched: true, summary: "" })}
              onClose={() => setPlanReview((cur) => (cur ? { ...cur, open: false } : cur))}
              onCreated={(name) => {
                if (planTrace.current) traceEvent({ ...planTrace.current, event: "proposal_saved", outcome: "profile_created" });
                planTrace.current = null;
                designChat.reset();
                setReference(previousReference.current);
                setPlanReview((cur) => (cur ? { ...cur, created: name, open: true } : cur));
                fetchProfiles().then(({ profiles }) => setProfiles(profiles)).catch(() => message.warning("未能刷新方案列表"));
              }}
              onOpenProfile={openCreatedProfile}
            />
          )}
          {!home && bodyView && profile && guide === profile && !loading && !source.loadError && (
            <FirstReport key={profile} profile={profile} sample={mockPreview} importVersion={importVersion}
              hasChapter={!!chapters.length} hasSection={!!flatSections.length} hasContent={hasContent}
              disabled={lockedDraft || editingBusy || trialBusy || refreshing || fieldDraft.dirty} running={running}
              onImport={() => setImportOpen(true)}
              onStructure={() => {
                setManual(true);
                if (!chapters.length) startChapter();
                else if (!flatSections.length) startSection(chapters[0].id);
                else dispatch({ type: "section", id: flatSections[0].section.id });
              }}
              onContent={() => {
                const target = activeSec ?? flatSections[0];
                if (!target) return;
                setManual(true);
                dispatch({ type: "section", id: target.section.id });
                onRightTabChange("picker");
              }}
              onRun={handleRun} />
          )}
          {bodyView && pendingChanges.length > 0 && (
            <PendingChanges
              items={pendingChanges}
              turns={pendingTurns}
              onAccept={acceptChange}
              onReject={rejectChange}
              onAcceptTurn={acceptTurn}
              onRejectTurn={rejectTurn}
              onUndoRound={undoRound}
            />
          )}
          {(editorTab === "fields" || seed.fields || fieldDraft.dirty || fieldDraft.saving) && (
            <div hidden={editorTab !== "fields"}>
              {!profile ? <div role="status">请先选择方案</div>
                : source.fieldsStatus !== "ready"
                  ? <div role="status">
                      {source.fieldsStatus === "error"
                        ? <>字段读取失败 <Button size="small" onClick={source.retryContext}>重试</Button></>
                        : "正在读取字段定义…"}
                    </div>
                  : <FieldsTab initialDraft={seed.fields} manual={manual} key={profile + ":" + epoch} profile={profile} fields={fields} onSaved={applyProfileFields}
                      onImport={() => setImportOpen(true)} onDraftState={setFieldDraft} saveRef={fieldSave}
                      disabled={running || saving} />}
            </div>
          )}
          {mountLedger && <div hidden={editorTab !== "ledgers"}>
            <Ledgers initialDraft={seed.ledgers} manual={manual} key={profile + ":" + epoch} profile={profile} metrics={profileMetrics} definitions={metricDefs}
              modules={modules} visible={editorTab === "ledgers" && view === "editor" && !home}
              fieldPreview={preview?.profile === profile && previewMode === "real" && !previewStale && !refreshing ? preview : null}
              proposal={ledgerProposal} onProposalDone={() => { liveLedgerProposal.current = null; setLedgerProposal(null); }}
              onDraftState={setLedgerDraft} saveRef={ledgerSave} snapshotRef={ledgerSnapshot}
              dataVersion={source.ledgerDataVersion} refreshingData={refreshing} bodyDraftBlocks={bodyDraft?.blocks}
              transfers={editorTab === "ledgers" ? { blocked: ledgerMoveBlocked, onSaved: ledgerMoveSaved } : undefined} />
          </div>}
          {editorTab !== "body" ? null : source.loadError ? (
            <div className="empty-canvas load-error" role="alert">
              <strong>{source.backendUnavailable ? "暂时连不上后端服务" : "加载方案失败"}</strong>
              <span className="empty-hint">{source.backendUnavailable
                ? "已自动重试。后端就绪后可再试，不需要修改方案。"
                : source.loadError}</span>
              {!source.backendUnavailable && <span className="empty-hint">请检查方案是否存在或配置是否正确。</span>}
              <div className="load-error-actions">
                <Button size="small" type="primary" onClick={() => source.retryLoad()}>重试</Button>
                <Dropdown
                  trigger={["click"]}
                  menu={{
                    items: profiles.map((p) => ({
                      key: p.name,
                      label: `${p.description || p.name}（${p.name}）`,
                    })),
                    onClick: ({ key }) => changeProfile(key),
                  }}
                >
                  <Button size="small">换一个方案</Button>
                </Dropdown>
              </div>
            </div>
          ) : source.backendWaiting || loading || regrouping ? (
            <div className="empty-canvas" role={source.backendWaiting ? "status" : undefined} aria-hidden={source.backendWaiting ? undefined : true}>
              <Spin />
              <span className="empty-hint">{source.backendWaiting ? "正在等待后端服务就绪…" : canvasLoadingLabel}</span>
            </div>
          ) : !activeSec ? (
            <div className="empty-canvas">
              {!chapters.length ? <>
                <strong>这份报告还没有章节</strong>
                {manual ? <Button type="primary" onClick={startChapter}>建立第一章</Button>
                : <Button onClick={() => showPane("chat")}>让 AI 规划章节</Button>}
              </> : !flatSections.length ? <>
                <strong>已有章节，下一步请添加小节</strong>
                {manual ? <Button type="primary" onClick={() => startSection(chapters[0].id)}>在「{chapters[0].title}」添加小节</Button>
                : <Button onClick={() => showPane("chat")}>让 AI 添加小节</Button>}
              </> : <Button onClick={() => dispatch({ type: "section", id: flatSections[0].section.id })}>打开第一个小节</Button>}
            </div>
          ) : (
            <div
              className="canvas-zoom" data-section={activeSec.section.id}
              style={{ "--canvas-zoom": effectiveZoom, zoom: effectiveZoom, width: canvasZoom === "fit" && !focusMode && effectiveZoom === 1 ? "100%" : paperWidth } as React.CSSProperties}
            >
              {canvasChapter && <ChapterOverviewHeading chapter={canvasChapter} values={overviewValues} stale={previewStale}
                onEdit={manual && !lockedDraft ? () => openChapterOverview(canvasChapter.id) : undefined}/>}
              <header className="canvas-head">
                <div className="canvas-eyebrow">
                  {preview?.title && <span>{preview.title}</span>}
                  {source.dataset && previewMode !== "mock" && <span className="dataset-version"
                    title={`本地数据集 ${source.dataset.datasetId} · ${source.dataset.rowCount} 行`}>
                    {previewMode === "real" && preview?.dataset && preview.dataset.version !== source.dataset.version
                      ? `画布 v${preview.dataset.version} · 最新 v${source.dataset.version}，请重新取数`
                      : source.dataset.version ? `本地数据 v${source.dataset.version} · ${source.dataset.rowCount} 行` : "本地文件 · 待导入"}
                  </span>}
                </div>
                <div className="section-heading">
                  <div className="section-title-group">
                    <h1 className="canvas-title">{activeSec.section.title}</h1>
                  </div>
                </div>
              </header>

              <ReportSheet key={activeSec.section.id} blocks={blocksOf(activeSec.section)}
                onEditBlock={lockedDraft || manual || editingBusy || loading || (designing && designChat.busy) ? undefined
                  : (index) => applyTemplateMode(true, { sectionId: activeSec.section.id, index })}
                updated={refreshFeedback === "updated" ? lastRealSuccessAt : null}>
              <OrderEvidence.Provider value={openOrderEvidence}>
                <CanvasBlocks blocks={blocksOf(activeSec.section)} sectionTitle={activeSec.section.title}
                  selectedIndex={selected?.sectionId === activeSec.section.id ? selected.idx : undefined}
                  summaryTrial={!!trialRun} manual={manual} zoom={effectiveZoom} theme={preview?.theme} columnNotes={preview?.columnNotes}
                  metricDefs={metricDefs} blockLoading={blockLoading}
                  actions={{ moveBlockTo, duplicateBlock, deleteBlock, focusBlock, groupBlocks, ungroupRow,
                    changeBlockShape, setRowRatios, removeRowChild, refreshPreview,
                    openTransfer: canTransfer && activeSec.section.renderer === "table_section"
                      ? block => setTransfer({ profile, source: activeSec.section.id, initial: [blockId(block)] })
                      : undefined }} />
              </OrderEvidence.Provider>
              </ReportSheet>

              {!blocksOf(activeSec.section).length ? (
                <div className="empty-section">
                  <strong>这个小节还没有内容</strong>
                  {manual ? <>
                <p>从现有指标中选择表格、图表或摘要，也可以先新建指标。</p>
                  <Button type="primary" className="add-btn" onClick={() => showPane("picker")}>添加第一个块</Button>
                </> : <Button onClick={() => showPane("chat")}>让 AI 补充内容</Button>}
                </div>
              ) : <div className="add-block-row" inert={!manual} aria-hidden={!manual}>
                <span className="line" />
                <Button className="add-btn" size="small" icon={<PlusOutlined />} aria-label="在本节添加块"
                  onClick={() => showPane("picker")}>添加块</Button>
                {canTransfer && activeSec.section.renderer === "table_section" && <>
                  {blocksOf(activeSec.section).length > 1 && <Button size="small" icon={<AppstoreOutlined />}
                    onClick={() => setTransfer({ profile, source: activeSec.section.id, initial: [] })}>批量编排</Button>}
                  <Button size="small" icon={<ExportOutlined />} onClick={() => setDeliveryRoute({ profile,
                    initial: blockId(currentBlock || blocksOf(activeSec.section)[0]) })}>交付去向</Button>
                </>}
                <span className="line" />
              </div>}
            </div>
          )}
        </div>

        {bodyView && paneWidth.dockFits && !loading && (
          <CanvasZoom zoom={effectiveZoom} fitting={canvasZoom === "fit"} onChange={setCanvasZoom} />
        )}

        </div>
        {manual && layout.right === "inspector-empty" && (
          <RightPanelEmpty onClick={() => showPane("inspector")} />
        )}
        <PanelDock split={layout.expanded && !dockedChatOverlay && paneWidth.canSideBySide}
          overlay={dockedChatOverlay || paneWidth.overlay || detachedChat}>
        {layout.expanded && !dockedChatOverlay && paneWidth.canSideBySide && (
          <PaneSplitter
            width={paneWidth.width}
            minWidth={paneWidth.minWidth}
            maxWidth={paneWidth.maxWidth}
            defaultWidth={paneWidth.defaultWidth}
            onPreview={paneWidth.preview}
            onCancel={paneWidth.endPreview}
            onCommit={paneWidth.commit}
            onCollapse={hidePane}
          />
        )}
        {layout.right === "picker" && activeSec && (
          <BlockPicker key={profile} section={activeSec.section.title}
            onCreate={() => openCreator()} status={contextIssue} moduleStatus={moduleIssue}
            rightTabs={rightTabs} onRightTabChange={showPane}
            metrics={profileMetrics} modules={modules} definitions={metricDefs}
            blocks={flatSections.flatMap(({ section }) => blocksOf(section))}
            onAdd={(block) => addBlock(activeSec.section.id, block)}
            onClose={() => {
              hidePane();
              scrollRef.current?.querySelector<HTMLButtonElement>(".add-btn")?.focus({ preventScroll: true });
            }} />
        )}
        {layout.right === "inspector" && (
          <ErrorBoundary level="block" label="属性面板">
            {overviewChapter ? <ChapterOverview key={overviewChapter.id} chapter={overviewChapter} values={overviewValues}
              labels={Object.fromEntries(profileMetrics.map(m => [m.id, m.title || m.id]))}
              disabled={editingBusy || lockedDraft || running} onChange={text=>setChapterOverview(overviewChapter.id,text)}
              onClose={()=>{setOverviewSelection(undefined);hidePane();}}
              tabs={rightTabs} onTabChange={showPane}/> : <Inspector
              key={currentBlock ? blockId(currentBlock) : "empty"}
              block={currentBlock}
              evidenceReview={selected && currentBlock?.type === "evidence_paragraphs" ? {
                profile, section:selected.sectionId, index:selected.idx,
                disabled:dirty || saving || refreshing || running || lockedDraft || pendingReview,
              } : undefined}
              numberDisplay={preview?.numberDisplay ?? undefined}
              onEditMetric={currentBlock?.metric && canEditMetric(currentBlock.metric) && metricDefs[currentBlock.metric]?.module !== "source_cleaning"
                ? () => openMetricEditor(currentBlock.metric) : undefined}
              tableOutput={["table", "pairs_long"].includes(currentBlock?.type || "") ? {
                profile, ledgers: ledgerDraft.value, blocks: flatSections.flatMap(({ section }) => blocksOf(section)),
              } : undefined}
              blockIndex={selected ? selected.idx + 1 : 1}
              blockTypeName={blockNames[currentBlock?.type ?? ""] || "内容块"}
              metrics={profileMetrics}
              openBindingEvidence={openOrderEvidence??undefined}
              fieldDefs={fields}
              sectionBlocks={(activeSec ? blocksOf(activeSec.section) : []).map((b) => ({
                label: [String(b.config?.title ?? ""), blockNames[b.type] || "内容块", b.metric].filter(Boolean).join(" · "),
                sample: b.sample === true,
              }))}
              onSelectBlock={(index) => activeSec && selectBlock(activeSec.section.id, index)}
              onUpdate={updateBlock}
              onDelete={() => deleteBlock()}
              onClose={hidePane}
              onPreviewMetric={handlePreviewMetric}
              trialBusy={trialBusy}
              theme={preview?.theme}
              onPlanColor={() => {
                if (lockedDraft || changedTabs.length) {
                  message.info("请先保存改动，再修改方案主色");
                  return;
                }
                if (loading || refreshing || saving || running) {
                  message.info("当前任务完成后可以修改方案主色");
                  return;
                }
                setOutputSettingsSignal(n => n + 1);
              }}
              unsavedCount={changeCount}
              groupEditor={currentBlock?.metric && metricDefs[currentBlock.metric]?.module==="source_cleaning" ? (
                <Button size="small" disabled={editingBusy || refreshing || running} onClick={()=>{
                  setEditingMetric(currentBlock.metric);setMetricModule("source_cleaning");
                }}>编辑清洗规则</Button>
              ) : currentBlock && groupFields.length > 0 && groupMetric?.module === "terms_distribution" && typeof groupMetric.field === "string" ? (
                <GroupFieldEditor key={groupKey}
                  draft={groupDraft?.key === groupKey && groupFields.includes(groupDraft.value) ? groupDraft.value : groupMetric.field}
                  onDraftChange={(value) => setGroupDraft({ key: groupKey, value })}
                  metric={currentBlock.metric} field={groupMetric.field} fields={groupFields}
                  disabled={groupDisabled} onSave={async field => { await handleGroupSave(field); await recovery.refreshBase().catch(() => {}); }} />
              ) : null}
              rightTabs={rightTabs}
              rightActiveTab="inspector"
              onRightTabChange={showPane}
            />}
          </ErrorBoundary>
        )}
        {layout.chatOpen && (
          <ErrorBoundary level="block" label="对话面板">
            <ChatPanel
              queue={chat.queue} delivered={chat.delivered} settled={chat.settled} notices={chat.notices} enqueue={chat.enqueue}
              cardScope={cardScope} catalog={catalogChat} onCardModule={name => {
                if (!resolveReference("module:" + name)) { message.info("该模块已不在当前目录，请重选。"); return false; }
                if (!designing) changeReference("module:" + name);
                return true;
              }}
              formalReview={(catalogChat && !!profile && chatReference.startsWith("module:") ||
                !catalogChat && (formalReview?.profile === profile && formalReview.conversation === chat.conversation ||
                  archiveOffer?.selection.profile === profile && archiveOffer.conversation === chat.conversation)) && <>
                {catalogChat && !!profile && chatReference.startsWith("module:") && (() => {
                  const name = chatReference.slice(7);
                  const schema = modules.find(item => item.name === name);
                  return schema && usableModule(schema) && !sourceRestriction(schema, !!source.dataset) &&
                    <div className="operation-proposal">
                      <span>由你确认参数后再加入当前方案</span>
                      <Button size="small" disabled={!!catalogAddDisabled} onClick={() => openCatalogAdd(name)}>添加到报告</Button>
                    </div>;
                })()}
                {!catalogChat && formalReview?.profile === profile && formalReview.conversation === chat.conversation && (
                  <div className="operation-proposal">
                    <span>{formalReview.proposal.kind === "rename-profile" ? "请求修改当前档案显示名" : `请求修改字段「${formalReview.proposal.field}」`}</span>
                    <Button size="small" disabled={chatBusy || formalBusy} onClick={() => void inspectFormal(formalReview)}>核对变更影响</Button>
                    <Button size="small" disabled={formalBusy} onClick={() => { formalPending.current = null; setFormalReview(null); }}>拒绝请求</Button>
                  </div>
                )}
                {!catalogChat && archiveOffer?.selection.profile === profile && archiveOffer.conversation === chat.conversation && (
                  <div className="operation-proposal">
                    <span>指定成品 · {archiveOffer.selection.filename} · {archiveOffer.selection.generatedAt}</span>
                    <Button size="small" disabled={chatBusy} onClick={() => {
                      if (source.currentProfile.current !== archiveOffer.selection.profile) return;
                      setArchiveToOpen(archiveOffer.selection); showArtifact(null); setArchiveOffer(null);
                    }}>打开这份成品</Button>
                  </div>
                )}
              </>}
              operation={catalogChat ? null : requested}
              onOperation={proceed => {
                if (!requested) return;
                if (proceed && (chatBusy || editingBusy || running || loading)) return;
                if (proceed && (pendingChanges.length || ledgerProposal)) {
                  message.info("请先处理待审提案，再核对正式操作。");
                  return;
                }
                setIntent(null);
                if (!proceed) { message.info("已拒绝，没有执行。"); return; }
                if (requested === "generate") handleRun();
                if (requested === "import") setImportOpen(true);
                if (requested === "save") void saveCurrent(false, true);
              }}
              messages={chat.messages}
              key={chat.conversation}
              savedDraft={chat.draft}
              pinned={paneWidth.canSideBySide && !focusMode ? !floatingChatOpen : undefined}
              floating={freeChat}
              overlay={detachedChat}
              onPin={toggleChatDock}
              onModelSettings={() => { setModelSettings(true); setSettingsOpen(true); }}
              onLocate={chatReference==="order-evidence" && previousEvidence.current ? ()=>{
                const previous=previousEvidence.current;
                if(previous?.session.profile===profile)setReadingEvidence(previous);
              } : chatReference.startsWith("module:") ? () => {
                goCatalog(chatReference.slice(7));
              } : !catalogChat && reference.startsWith("section:") ? () => {
                setEditorTab("body");
                dispatch({type:"section",id:reference.slice(8)});
                scrollRef.current?.scrollTo({top:0});
                if (dockedChatOverlay || (detachedChat && !freeChat)) closeChat();
              } : !catalogChat && (reference === "auto" && autoBlock || blockRefs.some(b => b.value === reference || "metric:"+b.block.metric === reference)) ? () => {
                const item = reference === "auto" ? autoBlock : blockRefs.find(b => b.value === reference || "metric:"+b.block.metric === reference);
                if (!item) return;
                setEditorTab("body");
                selectBlock(item.sec.section.id, item.idx);
                if (dockedChatOverlay || (detachedChat && !freeChat)) closeChat();
                requestAnimationFrame(() => {
                  const node = scrollRef.current?.querySelector<HTMLElement>(`[data-sort-id="${item.value}"]`);
                  node?.scrollIntoView({ block: "nearest", behavior: reducedMotion() ? "instant" : "smooth" });
                  node?.classList.add("locate-flash");
                  window.setTimeout(() => node?.classList.remove("locate-flash"), 1600);
                });
              } : undefined}
              onSeedUsed={() => setChatDraftSeed({ text: "", nonce: 0 })}
              draftSeed={chatDraftSeed}
              onSend={handleChatSend}
              onRetryTrial={catalogChat ? undefined : (trialMessage) => {
                const found = blockRefs.find(item => item.value === trialMessage.reference)
                  ?? blockRefs.find(item => item.label === trialMessage.referenceLabel);
                if (!found) {
                  message.info("原选区已不存在，请在要引用的内容块上重新试跑。");
                  return;
                }
                if (lockedDraft) { hideDraft(false); return; }
                applyTemplateMode(true);
                selectBlock(found.sec.section.id, found.idx);
                onRightTabChange("inspector");
                message.info("已定位原内容块，请在属性栏重新试跑后再引用。");
              }}
              reference={chatReference}
              options={refOptions.options}
              onReturn={leaveDesign}
              hasProfile={!!profile && (catalogChat || !designFromHome.current)}
              onReference={changeReference}
              invalidReference={!resolveReference(chatReference)}
              onReset={() => { if (!designing) changeReference("auto"); chat.reset(); }}
              onStop={chat.cancel}
              onCompact={() => void chat.compact()} compacting={chat.compacting} compactFeedback={chat.compactFeedback}
              busy={chat.busy || chat.compacting}
              steps={chat.steps}
              receipts={catalogChat ? [] : structureReceipts}
              trial={quotedTrial}
              pending={catalogChat ? [] : pendingChanges}
              undoableIds={catalogChat ? [] : undoableIds}
              onAccept={acceptChange}
              onReject={rejectChange}
              onUndo={undoAccepted}
              focusLabel={chatReference === "plan" ? (reviewing ? "继续设计 · " + (reviewing.plan.title || "待审方案") : "从零设计新报告")
                : !profile ? "还未选择报告"
                : !catalogChat && chatReference === "auto" && autoBlock?.title ? autoBlock.title
                : resolveReference(chatReference)?.label ?? "请重新选择关注内容"}
              onClose={closeChat}
              rightTabs={detachedChat || catalogChat ? undefined : rightTabs}
              onRightTabChange={showPane}
            />
          </ErrorBoundary>
        )}
        </PanelDock>
      </div>

      </div>
      {catalogAdd?.profile === profile && <Modal open title={`添加到报告 · ${aliasOf(catalogAdd.module) || catalogAdd.module}`}
        okText={catalogAdd.existing ? "添加到小节" : "继续配置指标"} cancelText="取消"
        okButtonProps={{ disabled: !!catalogAddDisabled || !catalogAdd.section ||
          (!catalogAdd.existing && !catalogCanCreate(catalogAdd.module)) }}
        onCancel={() => setCatalogAdd(undefined)}
        onOk={() => {
          if (catalogAddDisabled) return;
          if (catalogAdd.existing) {
            if (!bindCatalogMetric(catalogAdd.module, catalogAdd.section, catalogAdd.existing)) {
              message.info("小节或指标已变化，请重新选择。");
              return;
            }
          } else {
            if (!catalogCanCreate(catalogAdd.module)) return;
            setCatalogBinding({ module: catalogAdd.module, section: catalogAdd.section });
            setEditingMetric(null);
            setMetricModule(catalogAdd.module);
          }
          setCatalogAdd(undefined);
        }}>
        <p>将模块的结果作为内容块加到所选小节，正文在编辑器保存后生效。</p>
        <label htmlFor="catalog-add-section">目标小节</label>
        <Select virtual={false} id="catalog-add-section" value={catalogAdd.section || undefined} placeholder="选择要加入的小节"
          style={{width:"100%", margin:"6px 0 12px"}} options={catalogTargets}
          onChange={section => setCatalogAdd({ ...catalogAdd, section })} />
        <label htmlFor="catalog-add-config">指标配置</label>
        <Select virtual={false} id="catalog-add-config" value={catalogAdd.existing || (catalogCanCreate(catalogAdd.module) ? "" : undefined)} placeholder="选择已有配置或新建"
          allowClear={catalogCanCreate(catalogAdd.module)} style={{width:"100%", marginTop:6}}
          options={[...(catalogCanCreate(catalogAdd.module) ? [{ value: "", label: "新建指标配置" }] : []),
            ...catalogInstances(catalogAdd.module)]}
          onChange={existing => setCatalogAdd({ ...catalogAdd, existing:existing || "" })} />
      </Modal>}
      {metricModule !== null && (candidateIssue ? (
        <Modal title={editingMetric ? "编辑已有指标" : "新建指标"} open footer={null} onCancel={closeMetricCreator}>
          <p role="status">{candidateIssue.label}</p>
          {candidateIssue.retry && <Button onClick={candidateIssue.retry}>重试</Button>}
        </Modal>
      ) : (
        <MetricCreator local={!!source.dataset} key={profile+":"+(editingMetric??"new")} profile={profile} profileLabel={profileTitle}
          editId={editingMetric??undefined} initialModule={metricModule} modules={modules} poolFields={poolFields} metrics={profileMetrics} definitions={metricDefs}
          numberDisplay={preview?.numberDisplay ?? undefined} onDisplaySaved={applyDisplayPolicy}
          displayDisabled={!!changedTabs.length} impact={metricImpact}
          onLocate={use => {
            const section = catalogSections.find(s => s.id === use.sectionId);
            if (!section) return;
            setMetricModule(null);setEditingMetric(null);
            locateMetricUse(section,use.index);
          }}
          addTarget={catalogBinding ? catalogTargets.find(s => s.value === catalogBinding.section)?.label : undefined}
          onClose={closeMetricCreator} onCreated={refreshCreatedMetric} />
      ))}
      {metricScopeProfile === profile && !!profile && <MetricScopeMigration profile={profile}
        blocked={ledgerMoveBlocked} close={() => openMetricScopes("")} onSaved={async target => {
          if (source.currentProfile.current !== target) return;
          invalidateRealPreview();
          source.retryContext();
          await source.refreshSavedStructure();
          await recovery.refreshBase();
          resetPages(n => n + 1);
        }} />}
      {profileImportOpen && <ProfileImportModal onClose={() => setProfileImportOpen(false)}
        onSaved={source.retryList}
        onOpen={name => { setProfileImportOpen(false); changeProfile(name); }} />}
      {deliveryRoute?.profile === profile && <DeliveryRouteModal profile={profile} initial={deliveryRoute.initial}
        sections={chapters.flatMap(chapter => chapter.sections.filter(section => section.renderer === "table_section")
          .map(section => ({ id: section.id, chapter: chapter.id, title: section.title, blocks: blocksOf(section) })))}
        identify={blockId} ledgers={ledgerDraft.value} onClose={() => setDeliveryRoute(undefined)} onApply={applyDeliveryRoute}/>}
      {transfer?.profile === profile && (
        <BlockTransferModal source={transfer.source} initial={transfer.initial} targets={transferTargets()}
          close={() => setTransfer(undefined)}
          apply={async options => {
            if (!canTransfer) return "当前无法编辑草稿，请关闭后核对方案状态";
            const reason = await transferBlock({ source: transfer.source, ...options },
              ledgerDraft.value?.flatMap(ledger => ledger.sheets.map(sheet => sheet.sheetName)) ?? []);
            if (!reason) setTransfer(undefined);
            return reason;
          }} />
      )}
      {newProfileOpen && (
        <NewProfileModal
          profiles={profiles}
          blankSource={blankCopyProfile || undefined}
          onClose={() => { setNewProfileOpen(false); setBlankCopyProfile(""); }}
          onCreated={handleProfileCreated}
        />
      )}
      {materialOpen && profile && <AuxiliaryEvidenceModal key={profile} profile={profile}
        onClose={()=>setMaterialOpen(false)} onImported={()=>{invalidateRealPreview();setImportVersion(v=>v+1)}} />}
      {linkedSourcesOpen && profile && <LinkedSourcesModal key={profile} profile={profile}
        onClose={()=>setLinkedSourcesOpen(false)} onImported={()=>{invalidateRealPreview();setImportVersion(v=>v+1)}} />}
      {importOpen && profile && (
        <ImportDataModal
          profile={profile}
          initialFile={importDialog?.file}
          onClose={() => setImportOpen(false)}
          onPreview={() => {
            setImportOpen(false);
            setEditorTab("body");
            void handleRefreshPreview(true);
          }}
          onImported={(outcome) => {
            if (outcome !== "uncertain") void recovery.refreshBase().catch(() => {});
            setImportVersion(v => v + 1);
            invalidateRealPreview();
            if (outcome === "uncertain") return;
            void fetchProfile(profile).then((full) => {
              if (source.currentProfile.current === profile) applyProfileMetrics(full);
            }).catch(() => undefined);
          }}
          onOpenSettings={() => { setImportOpen(false); setSettingsOpen(true); }}
        />
      )}

      <RenameProfileModal profile={profile} profiles={profiles} profileTitle={profileTitle}
        initialTitle={renameTitle} blocked={!!parked || changedTabs.length > 0}
        onClose={() => setRenameTitle(undefined)} afterClose={() => profileMenu.current?.focus()}
        onRenamed={async title => {
          if (title !== undefined) {
            setPreview(current => current?.profile === profile ? { ...current, title } : current);
          }
          setProfiles((await fetchProfiles()).profiles);
          void recovery.refreshBase().catch(() => {});
        }} />

      {batchProfile && batchProfile===profile && <BatchDelivery key={profile} profile={profile}
        dirty={!!changedTabs.length} onClose={()=>setBatchProfile("")} />}
      {ruleProfile && ruleProfile===profile && <BusinessRuleReview key={profile} profile={profile} initial={ruleSeed}
        close={()=>{setRuleSeed(undefined);setRuleProfile("");}} changed={()=>{ void refreshPreview?.(); }}/>}
      {readingEvidence?.session.profile===profile&&<ReadingOrderEvidence session={readingEvidence.session} target={readingEvidence.target}
        close={backFromEvidence} ask={askAboutEvidence}/>}
      {sourceInfoProfile && sourceInfoProfile === profile && <ProfileSourceInfo key={profile} profile={profile}
        fetchedAt={fetchedAt} canvasSource={canvasSource} stale={previewStale}
        close={() => setSourceInfoProfile("")} migrate={() => { setSourceInfoProfile(""); setMigrationProfile(profile); }}
        copyBlank={changedTabs.length || !!lockedDraft || editingBusy || !!reviewing || chatBusy ? undefined : () => {
          setSourceInfoProfile(""); setBlankCopyProfile(profile); setNewProfileOpen(true);
        }} />}
      {migrationProfile && migrationProfile === profile && <ProfileMigrationModal key={profile} profile={profile} profiles={profiles}
        close={() => { setMigrationProfile(""); setSourceInfoProfile(profile); }}
        enabled={name => { setMigrationProfile(""); handleProfileCreated(name); }} />}
      <RunConfirmModal
        open={confirmOpen}
        profile={profile}
        detail={runDetail}
        source={runSource}
        fetchedAt={fetchedAt}
        checkError={runCheckError || approvalError}
        onRetry={() => setCheckAttempt(n => n + 1)}
        onSaveReportMonth={async (month, revision) => {
          if (runDelivery.kind !== "ordinary" || changedTabs.length || lockedDraft || formalLock.current) throw new Error("请先保存草稿并重新核对当前方案");
          await saveReportMonth(profile, month, revision);
          if (source.currentProfile.current !== profile) return;
          invalidateRealPreview();
          setApproval(null);
          setRunDetail(null);
          setRunSource(null);
          void recovery.refreshBase().catch(() => {});
          setCheckAttempt(n => n + 1);
        }}
        metrics={runMetrics}
        changed={unsavedNames} useSaved={useSaved} onUseSaved={setUseSaved}
        blockedReason={saveBlocked || ((useSaved || !changedTabs.length) && !approval ? "正在核对执行版本" : "")}
        submitting={savingAll || (running && runJob === null)}
        deliveryRoute={runDelivery}
        deliveryItem={returnToDelivery?.item}
        deliveryShowResolved={returnToDelivery?.showResolved}
        onLocateDelivery={locateDelivery}
        onCancel={() => { cancelConfirm(); setDeliveryReturn(undefined);setDeliveryJump(undefined); }}
        onOpenHistory={() => { cancelConfirm(); setHistoryOpen(true); }}
        onOpenBatch={()=>{cancelConfirm();setBatchProfile(profile)}}
        onConfirm={() => useSaved ? void startApproved() : void saveCurrent(true)}
        onOpenOutputSettings={() => {
          cancelConfirm();
          if (lockedDraft) { hideDraft(false); return; }
          setEditorTab("body");
          setManual(true);
          setOutputSettingsSignal((n) => n + 1);
        }}
      />

      {/*
        运行进度面板。
        后端 job 本来就返回 progress / logs，这里把它们显示出来，
        而不是只给用户一个转圈。失败时把 error 和过程日志一起摊开。
      */}
      <Modal open={Boolean(stopCandidate)} title="停止本次生成？" okText="确认停止" cancelText="继续生成"
        confirmLoading={stopBusy} okButtonProps={{danger: true}} onOk={() => void confirmStop()}
        onCancel={() => { if (!stopBusy) setStopCandidate(undefined); }}>
        <p>方案：{stopCandidate?.profile} · 任务：{stopCandidate?.id}</p>
        <p>只停止本任务。已有成品、原数据、草稿和其他任务不会删除或停止。</p>
        {stopError && <Alert type="error" showIcon message={stopError} />}
      </Modal>

      {!artifactOpen && <Modal
        title={
          runError ? "报告任务状态异常" : runJob?.status === "error"
            ? "报告生成失败"
            : runJob?.status === "done"
              ? (runJob.findingReview?.missing.length ? "文件已生成，核心发现待补齐"
                : contentNeedsReview(runJob.findingReview) ? "文件已生成，内容待核对" : "报告生成完成")
              : runJob?.status === "cancelled" ? "报告生成已停止"
                : runJob?.status === "cancelling" ? "正在停止报告生成"
                  : runJob?.status === "interrupted" ? "上次报告生成已中断" : "报告生成中"
        }
        open={runOpen && !(home && runJob?.status === "interrupted")}
        onCancel={closeRun}
        footer={
          runError || runJob?.status === "error" ? (
            <>
              {runJob?.status === "error" && !runError &&
                <Button type="primary" onClick={() => { closeRun(); handleRun(); }}>重新核对并生成</Button>}
              <Button onClick={resetRunState}>知道了</Button>
              <Button onClick={closeRun}>关闭</Button>
            </>
          ) : runJob?.status === "interrupted" ? (
            <>
              <Button onClick={closeRun} disabled={resumeBusy}>稍后</Button>
              <Button onClick={() => void chooseResume(restartRun)} disabled={resumeBusy}>重新开始</Button>
              {runJob.canResume && <Button type="primary" loading={resumeBusy}
                onClick={() => void chooseResume(continueRun)}>从断点继续</Button>}
            </>
          ) : (
            <>
              {runJob?.canCancel && <Button danger onClick={askStop}>停止本次生成</Button>}
              <Button onClick={closeRun}>
                {runJob?.status === "cancelling" ? "关闭窗口，后台继续清理" : running ? "关闭窗口，任务继续运行" : "关闭"}
              </Button>
            </>
          )
        }
        width={640}
      >
        {runError ? (
          <Alert type="error" showIcon description={runError} />
        ) : !runJob ? (
          <div className="run-pending">
            <Spin size="small" />
            <span>正在提交任务…</span>
          </div>
        ) : (
          <>
            <RunProgress key={runJob.id} job={runJob} history={historyTiming} />
            {runJob.status === "interrupted" && <Alert type="info" showIcon title="中断未发布半份报告"
              description={runJob.resumeReason || (runJob.canResume
                ? "已完成阶段可以继续沿用：" + (runJob.completedStages ?? []).map(checkpointName).join("、")
                : "上次未完成可复用的阶段，请重新开始。")} />}
            {runJob.status === "interrupted" && <p>重新开始会放弃本次断点并重新取数，已有成品不变。</p>}
            {runJob.status === "done" && <ReportFindingsNotice review={runJob.findingReview}
              onModelSettings={() => { closeRun(); setModelSettings(true); setSettingsOpen(true); }}
              onRerun={() => { closeRun(); handleRun(); }} />}
            {runJob.error && (
              (() => {
                const info = classifyRunError(runJob.error);
                return (
                  <Alert
                    type="error"
                    showIcon
                    message={info.title}
                    description={
                      <>
                        <div>{info.hint}</div>
                        <details className="run-error-raw">
                          <summary>原始错误信息</summary>
                          <pre>{runJob.error}</pre>
                        </details>
                      </>
                    }
                    className="run-error"
                  />
                );
              })()
            )}
            {runJob.outputs.length > 0 && (
              <div className="run-outputs">
                <div className="run-label">产物</div>
                <ul>
                  {runJob.outputs.map((o) => {
                    const href = artifactUrl(runJob.id, o.name);
                    const kind = artifactKind(o.name);
                    return (
                      <li key={o.name}>
                        <a
                          className="run-file"
                          href={href}
                          download={o.name}
                          title={`下载 ${o.name}`}
                        >
                          {o.rel || o.name}
                        </a>
                        <span className="run-kind">{kind}</span>
                        <span className="run-size">
                          {(o.size / 1024).toFixed(1)} KB
                        </span>
                        {runJob.outputs.length > 0 && (
                          <button
                            className="run-file-action"
                            aria-label={`预览 ${o.name}`}
                            onClick={() => showArtifact(runJob.id, o.name)}
                          >
                            预览
                          </button>
                        )}
                      </li>
                    );
                  })}
                </ul>
                {runJob.outputs.length > 0 && (
                  <Button
                    size="small"
                    className="run-view-artifact"
                    onClick={() => showArtifact(runJob.id)}
                  >
                    预览成品
                  </Button>
                )}
              </div>
            )}
            <div className="run-logs">
              <div className="run-label">过程日志</div>
              {runJob.logs.length === 0 ? (
                <div className="run-empty">暂无日志</div>
              ) : (
                <ol>
                  {runJob.logs.map((l, i) => (
                    <li key={i}>{l}</li>
                  ))}
                </ol>
              )}
            </div>
          </>
        )}
      </Modal>}

      {artifactOpen && <Modal
        title="产物预览"
        open
        onCancel={finishArchivePreview}
        footer={null}
        width="100%"
        className="artifact-screen"
        destroyOnHidden
      >
        <ArtifactPreview key={JSON.stringify([profile, artifactJobId, artifactFile, archiveToOpen?.version])}
          profile={profile} jobId={artifactJobId} filename={artifactFile}
          selection={archiveToOpen?.profile === profile ? archiveToOpen : undefined}
          onClose={finishArchivePreview} hasUnsavedDraft={changedTabs.length>0} onLocateDelivery={locateDelivery}
          onModelSettings={() => { finishArchivePreview(); setModelSettings(true); setSettingsOpen(true); }}
          onRerun={() => { finishArchivePreview(); closeRun(); handleRun(); }}
          onHistory={() => { finishArchivePreview(); setHistoryOpen(true); }} />
      </Modal>}

      <Modal
        title="历史报告"
        open={historyOpen && !archiveDraft}
        onCancel={() => setHistoryOpen(false)}
        footer={null}
        width={860}
        destroyOnHidden
      >
        <HistoryReports profile={profile} onContinue={setArchiveDraft} />
      </Modal>

      {archiveDraft && <ReportReviewDialog initialDraft={archiveDraft} close={() => setArchiveDraft(undefined)}
        openProfile={name => { setArchiveDraft(undefined); setHistoryOpen(false); source.retryList(); changeProfile(name); }} />}

      <Modal
        title={modelSettings ? "模型与思考档位" : "设置"}
        open={settingsOpen}
        onCancel={() => {setSettingsOpen(false);setModelSettings(false)}}
        footer={null}
        width={720}
        destroyOnHidden
      >
        {settingsOpen && <SettingsForm modelOnly={modelSettings} />}
      </Modal>
    </div>
    </NumberDisplayContext.Provider>
  );
}

export default App;
