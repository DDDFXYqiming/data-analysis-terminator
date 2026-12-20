import "./Ledgers.css";
import { useContext, useEffect, useLayoutEffect, useImperativeHandle, useMemo, useRef, useState } from "react";
import { Button, Empty, Input, InputNumber, Modal, Select, Spin, Tag, message } from "antd";
import {
  DeleteOutlined,
  PlusOutlined,
  UndoOutlined,
  PlayCircleOutlined,
} from "@ant-design/icons";
import { confirmAction } from "../operations";
import { traceEvent, type ChatTrace } from "../chat/telemetry";
import { fetchLedgers, fetchOpeningLedgers, dryRunLedgers, fetchProfile, humanError } from "../api";
import type { LedgersResult, Ledger, LedgerSheet, LedgerColumn } from "../api";
import { HintIcon } from "./HintIcon";
import { ColumnNumberDisplay } from "./NumberDisplayFields";
import { NumberDisplayContext } from "../numberDisplayContext";
import type { ColumnDisplay } from "../numberDisplay";
import { metricOptions as metricSelectOptions } from "../metricLabels";
import { COLUMN_KEY_LABELS, columnLabelFor } from "../ledgerLabels";

import LedgerFields, { createFieldLoader } from "./LedgerFields";
import { ledgerPreviewFields } from "../ledgerFieldChoices";
import type { ModuleSchema, ReportPreview } from "../types";
import { LedgerTransfers } from "./LedgerTransfers";
import { LedgerSheetBatch } from "./LedgerSheetBatch";
import LedgerHeaderBatch from "./LedgerHeaderBatch";
import { applyHeaderLedgers } from "../ledgerHeaderPlan";
import { LedgerHeaderReviewPanel, useHeaderReview } from "./LedgerHeaderReview";
import { attachHeaderReview, headerProofs, headerReviewMarker, ledgerOptionsForSave } from "../ledgerHeaderReview";
import { LedgerScopeBatch, LedgerScopeReview } from "./LedgerExportReview";
import LedgerComposeEditor from "./LedgerComposeEditor";
import { compositionOf, validateComposeDrafts } from "../ledgerCompose";
import LedgerRowFilter from "./LedgerRowFilter";
import LedgerGroupField from "./LedgerGroupField";
import LedgerReconciliation, { type CheckRule, checkSlot, checkTableId } from "./LedgerReconciliation";
import LedgerBusinessFields from "./LedgerBusinessFields";
import { groupKey, groupingChanged, groupingOptions, validateGrouping, validateGroupingRoutes } from "../ledgerGrouping";
import { ledgerFilterSummary, withLedgerRowFilter, type LedgerRowFilter as RowFilter } from "../ledgerRowFilter";
import { linkedSheets, linkedWorksheetShapeChanged, validateLinkedSheetNames } from "../ledgerSheetBatch";
import { ArrowDownOutlined, ArrowUpOutlined } from "@ant-design/icons";

export type LedgerDraftSnapshot = {
  profile: string;
  status: "loading" | "ready" | "invalid";
  revision?: string;
  dirty?: boolean;
  text?: string;
};

const MAX_EXCEL_DATA_ROWS = 1_048_575;
const DEFAULT_SHEET_ROWS = 500;

function ledgerConfig(drafts: Ledger[]): Record<string, unknown> {
  validateComposeDrafts(drafts);
  const entries = new Map<string, unknown>();
  for (const ledger of drafts) {
    const key = ledger.key.trim();
    if (!key) throw new Error("台账名不能为空");
    if (entries.has(key)) throw new Error(`台账名「${key}」重复`);
    for (const sheet of ledger.sheets) {
      if (!sheet.rows.trim()) throw new Error(`请为「${sheet.sheetName || key}」选择取数来源`);
      if (sheet.options.limit_unbounded !== true && !sheet.options.nested && sheet.options.limit !== undefined) {
        const n = Number(sheet.options.limit);
        if (!Number.isInteger(n) || n < 1 || n > MAX_EXCEL_DATA_ROWS) {
          throw new Error(`「${sheet.sheetName || key}」的导出行数必须在 1 至 ${MAX_EXCEL_DATA_ROWS} 之间`);
        }
      }
      validateGrouping(sheet, sheet.sheetName || key);
      const pageRows = sheet.options.page_rows;
      if (pageRows !== undefined && (typeof pageRows !== "number" || !Number.isInteger(pageRows) ||
          pageRows < 1 || pageRows > MAX_EXCEL_DATA_ROWS)) {
        throw new Error(`「${sheet.sheetName || key}」每张表最多数据行必须在 1 至 ${MAX_EXCEL_DATA_ROWS} 之间`);
      }
      if (!sheet.columns.some(c => c.key.trim())) throw new Error(`请为「${sheet.sheetName || key}」至少选择一列`);
      if (sheet.columns.some(c => c.label.trim() && !c.key.trim())) throw new Error(`「${sheet.sheetName || key}」中有列名缺少列键`);
    }
    entries.set(key, {
      ...ledgerOptionsForSave(ledger.options),
      metric: ledger.metric.trim(),
      sheets: ledger.sheets.map((sheet) => ({
        ...sheet.options,
        sheet_name: sheet.sheetName.trim(),
        rows: sheet.rows.trim(),
        columns: sheet.columns
          .filter((column) => column.key.trim())
          .map((column) => ({
            ...column.options,
            key: column.key.trim(),
            label: column.label.trim() || columnLabelFor(column.key),
          })),
      })),
    });
  }
  return Object.fromEntries(entries);
}

function blankColumn(): LedgerColumn {
  return { key: "", label: "", options: {} };
}

function blankSheet(sheetName: string): LedgerSheet {
  return { sheetName, rows: "", columns: [blankColumn()], options: { strict_row_source: true } };
}

function blankLedger(taken: Set<string>): Ledger {
  let n = 1;
  while (taken.has(`ledger_${n}`)) n += 1;
  return {
    key: `ledger_${n}`,
    metric: "",
    options: {},
    sheets: [blankSheet("Sheet1")],
  };
}

function ledgerFromConfig(key: string, config: Record<string, unknown>): Ledger {
  const rawSheets = Array.isArray(config.sheets) ? config.sheets : [];
  const sheets: LedgerSheet[] = rawSheets
    .filter((s): s is Record<string, unknown> => !!s && typeof s === "object")
    .map((s, i) => {
      const rawCols = Array.isArray(s.columns) ? s.columns : [];
      const columns: LedgerColumn[] = rawCols
        .filter((c): c is Record<string, unknown> => !!c && typeof c === "object")
        .map(({ key, label, options, ...rest }) => ({
          key: String(key ?? ""),
          label: String(label ?? ""),
          options: { ...rest, ...(options as Record<string, unknown> | undefined) },
        }));
      const { sheet_name, sheetName, rows, columns: _columns, options, ...rest } = s;
      const nested = options && typeof options === "object" && !Array.isArray(options) ? options : {};
      // A frozen config has the stored shape: the renderer reads flat keys. A
      // panel DTO uses camelCase and wraps options; do not activate shadowed
      // nested keys when round-tripping a real stored config.
      const sheetOptions = typeof sheet_name === "string"
        ? { ...rest, ...(options === undefined ? {} : { options }) }
        : { ...nested, ...rest };
      return {
        sheetName: String(sheet_name ?? sheetName ?? `Sheet${i + 1}`),
        rows: String(rows ?? ""),
        columns: columns.length ? columns : [blankColumn()],
        options: sheetOptions,
      };
    });
  const { metric, sheets: _drop, ...rest } = config;
  return {
    key,
    metric: String(metric ?? ""),
    options: rest,
    sheets: sheets.length ? sheets : [blankSheet("Sheet1")],
  };
}

function SheetPreviewTable({
  ledger,
  sheet,
  sheetIndex,
  dryResult,
  stale,
}: {
  ledger: Ledger;
  sheet: LedgerSheet;
  sheetIndex: number;
  dryResult: Awaited<ReturnType<typeof dryRunLedgers>> | null;
  stale?: boolean;
}) {
  if (!dryResult) {
    return (
      <div className="sheet-preview-empty">
        {stale ? "这张表的预览已过期，请点上方按钮重新取数。" : "点「看这张表长什么样」，按当前列定义取一次数，看看导出后的样子。"}
      </div>
    );
  }
  const mine = dryResult.sheets.find(
    (sh) => sh.ledger === ledger.key.trim() && sh.sheetIndex === sheetIndex,
  );
  if (!mine) {
    return <div className="sheet-preview-empty">试跑结果里没有这张表（可能刚重命名，再点一次）。</div>;
  }
  if (mine.error) {
    return <div className="sheet-preview-error">这张表取不到数：{mine.error}</div>;
  }
  const labels = (mine.header ?? []).map((h, i) => {
    const col = sheet.columns.find((c) => c.key === h) ?? sheet.columns[i];
    const label = String(col?.label ?? "").trim();
    return label || h;
  });
  const unnamed = (mine.header ?? []).filter((h, i) => {
    const col = sheet.columns.find((c) => c.key === h) ?? sheet.columns[i];
    const key = String(col?.key ?? "").trim();
    return !String(col?.label ?? "").trim() && columnLabelFor(key) === key;
  });
  return (
    <div className="sheet-preview">
      <div className="sheet-preview-head">
        <span>
          导出预览 · 前 {mine.rows?.length ?? 0} 行
          {typeof mine.totalRows === "number" && ` · 预计写入 ${mine.totalRows} 行`}
        </span>
        {mine.mock && <Tag color="warning">示例数据</Tag>}
      </div>
      {mine.mock && mine.mockReason && (
        <div className="sheet-preview-note">{mine.mockReason}</div>
      )}
      {mine.scopeNote && <div className="sheet-preview-note">{mine.scopeNote}</div>}
      <LedgerScopeReview sheet={mine}/>
      <table className="sheet-preview-table">
        <thead>
          <tr>
            {labels.map((h, j) => (
              <th key={j}>{h}</th>
            ))}
          </tr>
        </thead>
        <tbody>
          {(mine.rows ?? []).map((row, r) => (
            <tr key={r}>
              {row.map((cell, c) => (
                <td key={c}>{String(cell ?? "")}</td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
      {unnamed.length > 0 && (
        <div className="sheet-preview-note">
          这些列还没填显示名，导出时会直接用字段名：{unnamed.join("、")}
        </div>
      )}
    </div>
  );
}

function SheetSummary({ sheet, index }: { sheet: LedgerSheet; index: number }) {
  return (
    <div className="ledger-sheet-summary">
      <strong>{sheet.sheetName || `工作表 ${index + 1}`}</strong>
      <span>{sheet.columns.filter(c => c.key).map(c => c.label || columnLabelFor(c.key)).join("、") || "暂无列"}</span>
      {groupKey(sheet) && <span>按列拆表：{groupingOptions(sheet).find(c => c.value === groupKey(sheet))?.label || groupKey(sheet)}</span>}
      {"row_filter" in sheet.options && <span>行筛选：{ledgerFilterSummary(sheet.options,
        key => sheet.columns.find(col => col.key === key)?.label || columnLabelFor(key))}</span>}
    </div>
  );
}

export default function Ledgers({
  manual,
  initialDraft,
  onDraftState,
  saveRef,
  profile,
  metrics = [],
  definitions,
  modules,
  fieldPreview,
  visible,
  proposal,
  onProposalDone,
  snapshotRef,
  dataVersion,
  refreshingData,
  bodyDraftBlocks,
  transfers,
}: {
  manual: boolean;
  initialDraft?: Ledger[];
  onDraftState: (state: { dirty: boolean; saving: boolean; loading?: boolean; value?: Ledger[] }) => void;
  saveRef: React.Ref<(revision?: string) => Promise<boolean>>;
  profile: string;
  definitions: Record<string, Record<string, unknown>>;
  modules: ModuleSchema[];
  fieldPreview?: ReportPreview | null;
  visible: boolean;
  metrics?: { id: string; module?: string; title?: string; field?: string }[];
  proposal?: {
    ledgerKey: string;
    config: Record<string, unknown>;
    isNew: boolean;
    summary: string;
    baseText?: string;
    baseRevision?: string;
    stepId?: string;
    trace?: ChatTrace;
    draftId?: string;
  } | null;
  onProposalDone?: () => void;
  snapshotRef: React.MutableRefObject<LedgerDraftSnapshot>;
  dataVersion: number;
  refreshingData: boolean;
  bodyDraftBlocks?: Record<string, unknown>;
  transfers?: { blocked: boolean; onSaved: (profile: string) => Promise<void> };
}) {
  const display = useContext(NumberDisplayContext);
  const activeProfile = useRef(profile);
  activeProfile.current = profile;
  const appliedProposal = useRef<{ proposalId: string; stepId?: string; trace?: ChatTrace; draftId: string } | undefined>(undefined);
  useEffect(() => {
    activeProfile.current = profile;
    return () => { activeProfile.current = ""; };
  }, [profile]);
  const [data, setData] = useState<LedgersResult | null>(null);
  const [drafts, setDrafts] = useState<Ledger[]>([]);
  const liveDrafts = useRef(drafts);
  liveDrafts.current = drafts;
  const liveBodyDrafts = useRef(bodyDraftBlocks);
  liveBodyDrafts.current = bodyDraftBlocks;
  const [batch, setBatch] = useState<{ base: Ledger[]; render: unknown; open: boolean }>();
  const [batchLoading, setBatchLoading] = useState(false);
  const [headerBatch, setHeaderBatch] = useState<{ base: Ledger[]; protectedNames: Set<string> }>();
  const headerEntry = useRef<HTMLButtonElement | HTMLAnchorElement>(null);
  const restoreHeaderFocus = useRef(false);
  useEffect(()=>{
    if (headerBatch || !restoreHeaderFocus.current) return;
    restoreHeaderFocus.current = false;
    headerEntry.current?.focus();
  },[headerBatch]);
  const closeHeaderBatch = () => {
    restoreHeaderFocus.current = true;
    setHeaderBatch(undefined);
  };
  const openHeaderBatch = async () => {
    if (!data || saving || batchLoading) return;
    const base = drafts;
    setBatchLoading(true);
    try {
      const profileConfig = await fetchProfile(profile);
      if (activeProfile.current !== profile || liveDrafts.current !== base || profileConfig.revision !== data.revision) {
        throw new Error("正式版本或草稿已变化，重新打开台账后再导入");
      }
      const links = linkedSheets(profileConfig.parts.render, liveBodyDrafts.current, base);
      setHeaderBatch({base, protectedNames:new Set([...links.routed, ...links.checked, ...(links.composed ?? [])])});
    } catch (e) { if (activeProfile.current === profile) message.warning(humanError(e)); }
    finally { if (activeProfile.current === profile) setBatchLoading(false); }
  };
  const [compose, setCompose] = useState<{ base: Ledger[]; render: unknown; open: boolean; selected?: { li: number; si: number } }>();
  const [batchUndo, setBatchUndo] = useState<{ previous: Ledger[]; applied: Ledger[]; dirty: boolean }>();
  const [loading, setLoading] = useState(false);
  const [loadFailed, setLoadFailed] = useState(false);
  const [saving, setSaving] = useState(false);
  const [recheckingHeaders, setRecheckingHeaders] = useState(false);
  const [pendingGroup, setPendingGroup] = useState<string>();
  const pendingHeaders = useMemo(() => drafts.filter(headerReviewMarker), [drafts]);
  const pendingGroups = useMemo(() => headerProofs(pendingHeaders), [pendingHeaders]);
  const activePending = pendingGroups.find(group=>group.token===pendingGroup)?.token ?? pendingGroups[0]?.token;
  const reviewHeaders = useMemo(() => pendingHeaders.length <= 100 ? pendingHeaders :
    pendingHeaders.filter(ledger=>headerReviewMarker(ledger)===activePending), [pendingHeaders, activePending]);
  const pendingConfig = useMemo(() => {
    if (!reviewHeaders.length) return undefined;
    try { return ledgerConfig(reviewHeaders); } catch { return undefined; }
  }, [reviewHeaders]);
  const pendingReview = useHeaderReview({profile,revision:data?.revision ?? "",dataVersion,
    disabled:saving || refreshingData || !recheckingHeaders}, pendingConfig);
  const [tested, setTested] = useState<{
    result: Awaited<ReturnType<typeof dryRunLedgers>>;
    drafts: Ledger[];
    dataVersion: number;
  } | null>(null);
  const dryRequest = useRef<AbortController | null>(null);
  const [drying, setDrying] = useState(false);
  const stale = tested !== null && (tested.dataVersion !== dataVersion || tested.drafts !== drafts);
  const dryResult = stale || refreshingData ? null : tested?.result ?? null;
  const liveDryResult = useRef(dryResult);
  liveDryResult.current = dryResult;

  useLayoutEffect(() => {
    setDrying(false);
    return () => {
      dryRequest.current?.abort();
      dryRequest.current = null;
    };
  }, [profile, dataVersion, drafts, refreshingData]);
  const [dirty, setDirty] = useState(false);
  const loadFields = useMemo(() => createFieldLoader(definitions, modules, ledgerPreviewFields(fieldPreview)),
    [definitions, modules, fieldPreview, dataVersion]);
  const compact = drafts.reduce((count, ledger) => count + ledger.sheets.length, 0) > 6;
  const [activeSheet, setActiveSheet] = useState<{ li: number; si: number }>();
  const [opening, requestFocus] = useState<{ li: number; si: number }>();
  const active = activeSheet && drafts[activeSheet.li]?.sheets[activeSheet.si] ? activeSheet
    : { li: drafts.findIndex(ledger => !!ledger.sheets.length), si: 0 };
  const selectSheet = (li: number, si: number) => {
    setActiveSheet({ li, si });
    requestFocus({ li, si });
  };
  useLayoutEffect(() => {
    if (!opening || !visible || !manual) return;
    document.querySelector<HTMLInputElement | HTMLButtonElement>(
      `[data-ledger-edit="${opening.li}:${opening.si}"] .ledger-sheet-name-input, [data-ledger-edit="${opening.li}:${opening.si}"] .ledger-actions button`,
    )?.focus({ preventScroll: true });
    requestFocus(undefined);
  }, [opening, visible, manual]);
  const [renaming, setRenaming] = useState<number | null>(null);
  const snapshot = useMemo<LedgerDraftSnapshot>(() => {
    if (loading || (!data && !loadFailed)) return { profile, status: "loading" };
    if (!data) return { profile, status: "invalid" };
    try {
      const text = JSON.stringify(ledgerConfig(drafts));
      return { profile, status: "ready", revision: data.revision, dirty, text };
    } catch {
      return { profile, status: "invalid", revision: data.revision, dirty };
    }
  }, [profile, data, drafts, dirty, loading, loadFailed]);

  useEffect(() => {
    snapshotRef.current = snapshot;
  }, [snapshot, snapshotRef]);

  useEffect(() => {
    let cancelled = false;
    setLoading(true);
    setLoadFailed(false);
    if (snapshotRef.current.profile === profile) {
      snapshotRef.current = { profile, status: "loading" };
    }
    fetchOpeningLedgers(profile)
      .then((r) => {
        if (cancelled) return;
        setData(r);
        setDrafts(initialDraft ?? r.ledgers);
        setDirty(!!initialDraft);
      })
      .catch((e: any) => {
        if (cancelled) return;
        setData(null);
        setDrafts([]);
        setLoadFailed(true);
        message.error(`加载台账失败：${e.message}`);
      })
      .finally(() => {
        if (!cancelled) setLoading(false);
      });
    return () => {
      cancelled = true;
      if (snapshotRef.current.profile === profile) {
        snapshotRef.current = { profile, status: "loading" };
      }
    };
  }, [profile]);

  const metricOptions = useMemo(() => metricSelectOptions(metrics), [metrics]);

  const patchLedger = (li: number, patch: Partial<Ledger>) => {
    setDrafts((prev) => prev.map((l, i) => (i === li ? { ...l, ...patch } : l)));
    setDirty(true);
  };

  const applyChecks = (li:number,si:number,rules:CheckRule[]) => {
    if (saving || liveDrafts.current!==drafts) return false;
    const allocated = new Map<string,string>();
    const tableId = (slot:string | undefined) => {
      if (!slot?.startsWith("draft:")) return slot;
      const [l,s] = slot.split(":").slice(1).map(Number);
      if (!drafts[l]?.sheets[s]) return slot;
      const id=allocated.get(slot) ?? checkTableId();
      allocated.set(slot,id);
      return id;
    };
    const next = rules.map(rule => ({
      ...rule,
      actual: rule.actual.kind !== "combine" ? rule.actual :
        {...rule.actual,terms:rule.actual.terms.map(term=>({...term,table:tableId(term.table)}))},
      control: rule.control.kind !== "cell" ? rule.control : {...rule.control,table:tableId(rule.control.table)!},
    }));
    if (next.some(r=>(r.actual.kind==="combine" && r.actual.terms.some(t=>t.table?.startsWith("draft:"))) ||
                     (r.control.kind==="cell" && r.control.table.startsWith("draft:")))) return false;
    setDrafts(drafts.map((l,i)=>({...l,sheets:l.sheets.map((s,j)=>{
      const id=allocated.get(checkSlot(i,j));
      const current=i===li&&j===si;
      return id || current ? {...s, options:{...s.options,...(id?{reconciliation_id:id}:{}),
        ...(current?{reconciliation:next}:{})}} : s;
    })})));
    setDirty(true);
    return true;
  };

  const patchSheet = (li: number, si: number, patch: Partial<LedgerSheet>) => {
    setDrafts((prev) =>
      prev.map((l, i) =>
        i === li
          ? { ...l, sheets: l.sheets.map((s, j) => (j === si ? {
              ...s, ...patch,
              options: { ...s.options, ...patch.options, ...(patch.rows != null ? { strict_row_source: true } : {}) },
            } : s)) }
          : l
      )
    );
    setDirty(true);
  };

  const changeSheetFilter = (li: number, si: number, base: LedgerSheet, filter?: RowFilter) => {
    if (saving || liveDrafts.current[li]?.sheets[si] !== base) return;
    setDrafts(prev => prev.map((ledger, i) => i !== li ? ledger : { ...ledger,
      sheets: ledger.sheets.map(s => s !== base ? s : { ...s, options: withLedgerRowFilter(s.options, filter) }),
    }));
    setDirty(true);
  };

  const patchColumn = (li: number, si: number, ci: number, patch: Partial<LedgerColumn>) => {
    setDrafts((prev) =>
      prev.map((l, i) =>
        i === li
          ? {
              ...l,
              sheets: l.sheets.map((s, j) =>
                j === si
                  ? {
                      ...s,
                      columns: s.columns.map((c, k) => (k === ci ? { ...c, ...patch } : c)),
                    }
                  : s
              ),
            }
          : l
      )
    );
    setDirty(true);
  };

  const addLedger = () => {
    const taken = new Set(drafts.map((d) => d.key));
    setDrafts((prev) => [...prev, blankLedger(taken)]);
    selectSheet(drafts.length, 0);
    setDirty(true);
  };

  const commitRename = (li: number, raw: string) => {
    const clean = raw.trim();
    if (!clean || clean === drafts[li]?.key.trim()) {
      setRenaming(null);
      return;
    }
    if (drafts.some((d, i) => i !== li && d.key.trim() === clean)) {
      message.error(`台账名「${clean}」重复`);
      return;
    }
    patchLedger(li, { key: clean });
    setRenaming(null);
  };

  const removeLedger = (li: number) => {
    const target = drafts[li];
    if (!target) return;
    const name = target.key.trim() || "（未命名）";
    const sheets = target.sheets.length;
    const metric = target.metric.trim();
    const sharedWith = drafts
      .filter((d, i) => i !== li && metric && d.metric.trim() === metric)
      .map((d) => d.key.trim() || "（未命名）");
    const parts = [`台账「${name}」及其 ${sheets} 张工作表配置会一起删除。`];
    if (metric) {
      parts.push(
        sharedWith.length
          ? `指标「${metric}」还被台账 ${sharedWith.join("、")} 使用，那份不受影响。`
          : `指标「${metric}」只被这一个台账使用，删掉后这张表不再产出。`,
      );
    }
    Modal.confirm({
      title: "删除台账？",
      content: parts.join(" "),
      okText: "删除",
      okButtonProps: { danger: true },
      cancelText: "取消",
      onOk: () => {
        setDrafts((prev) => prev.filter((_, i) => i !== li));
        setActiveSheet(current => !current || li === current.li ? undefined
          : li < current.li ? { ...current, li: current.li - 1 } : current);
        setDirty(true);
      },
    });
  };

  const addSheet = (li: number) => {
    selectSheet(li, drafts[li].sheets.length);
    setDrafts((prev) =>
      prev.map((l, i) =>
        i === li
          ? {
              ...l,
              sheets: [
                ...l.sheets,
                blankSheet(`Sheet${l.sheets.length + 1}`),
              ],
            }
          : l
      )
    );
    setDirty(true);
  };

  const removeSheet = (li: number, si: number) => {
    const target = drafts[li];
    const sheet = target?.sheets[si];
    if (!target || !sheet) return;
    const ledgerName = target.key.trim() || "（未命名）";
    const sheetName = sheet.sheetName.trim() || `Sheet${si + 1}`;
    const cols = sheet.columns.length;
    const only = target.sheets.length <= 1;
    Modal.confirm({
      title: `删除工作表「${sheetName}」？`,
      content: `会删除台账「${ledgerName}」里的这张工作表（${sheetName}），含 ${cols} 列定义。` + (only ? " 这是该台账唯一的工作表。" : ""),
      okText: "删除",
      okButtonProps: { danger: true },
      cancelText: "取消",
      onOk: () => {
        setDrafts((prev) =>
          prev.map((l, i) =>
            i === li ? { ...l, sheets: l.sheets.filter((_, j) => j !== si) } : l
          )
        );
        setActiveSheet(current => !current || li !== current.li ? current
          : si === current.si ? undefined : si < current.si ? { ...current, si: current.si - 1 } : current);
        setDirty(true);
      },
    });
  };

  const addColumn = (li: number, si: number) => {
    setDrafts((prev) =>
      prev.map((l, i) =>
        i === li
          ? {
              ...l,
              sheets: l.sheets.map((s, j) =>
                j === si ? { ...s, columns: [...s.columns, blankColumn()] } : s
              ),
            }
          : l
      )
    );
    setDirty(true);
  };

  const removeColumn = (li: number, si: number, ci: number) => {
    setDrafts((prev) =>
      prev.map((l, i) =>
        i === li
          ? {
              ...l,
              sheets: l.sheets.map((s, j) =>
                j === si ? { ...s, columns: s.columns.filter((_, k) => k !== ci) } : s
              ),
            }
          : l
      )
    );
    setDirty(true);
  };

  const incoming = proposal && ledgerFromConfig(proposal.ledgerKey, proposal.config);
  let proposalStale = Boolean(proposal);
  if (proposal?.baseText != null && proposal.baseRevision && data) {
    try {
      const exists = drafts.some(draft => draft.key.trim() === proposal.ledgerKey.trim());
      proposalStale = exists === proposal.isNew || JSON.stringify(ledgerConfig(drafts)) !== proposal.baseText
        || proposal.baseRevision !== data.revision;
    } catch {
      proposalStale = true;
    }
  }
  const applyProposal = () => {
    if (!proposal || !incoming) return;
    if (proposalStale) {
      message.warning("台账草稿或保存版本已经变化，这份建议已失效。请拒绝后重新让 AI 生成。");
      return;
    }
    setDrafts((prev) => {
      const at = prev.findIndex((d) => d.key.trim() === proposal.ledgerKey.trim());
      if (proposal.isNew) return at < 0 ? [...prev, incoming] : prev;
      if (at < 0) return prev;
      const next = [...prev];
      next[at] = incoming;
      return next;
    });
    setDirty(true);
    const proposalId = proposal.stepId || `ledger-${proposal.ledgerKey}-${Date.now().toString(36)}`;
    traceEvent({ trace: proposal.trace, event: "proposal_accepted", proposalId, stepId: proposal.stepId, draftId: proposal.draftId });
    appliedProposal.current = { proposalId, stepId: proposal.stepId, trace: proposal.trace, draftId: proposal.draftId || proposal.trace?.turnId || proposalId };
    onProposalDone?.();
    message.success(
      proposal.isNew
        ? `已加入台账「${proposal.ledgerKey}」，记得点保存`
        : `已覆盖台账「${proposal.ledgerKey}」，记得点保存`,
    );
  };

  const dismissProposal = () => {
    if (proposal) {
      traceEvent({
        trace: proposal.trace, event: "proposal_rejected",
        proposalId: proposal.stepId || `ledger-${proposal.ledgerKey}-${Date.now().toString(36)}`,
        stepId: proposal.stepId, draftId: proposal.draftId || proposal.trace?.turnId,
      });
    }
    appliedProposal.current = undefined;
    onProposalDone?.();
  };

  useLayoutEffect(() => {
    if (!initialDraft || data) onDraftState({ dirty, saving, loading, value: dirty ? drafts : undefined });
  }, [dirty, saving, onDraftState, drafts, initialDraft, data, loading]);

  const confirmReset = () => Modal.confirm({
    title: "放弃台账的全部未保存改动？",
    content: "将恢复到上次保存的内容，此后做的修改会丢失。",
    okText: "放弃改动",
    okButtonProps: { danger: true },
    cancelText: "继续编辑",
    onOk: reset,
  });

  const reset = () => {
    if (appliedProposal.current) {
      const applied = appliedProposal.current;
      traceEvent({
        trace: applied.trace, event: "proposal_expired", proposalId: applied.proposalId,
        stepId: applied.stepId, draftId: applied.draftId,
      });
      appliedProposal.current = undefined;
    }
    setDrafts(data?.ledgers ?? []);
    setRecheckingHeaders(false);
    setDirty(false);
  };

  const openBatch = async (combine?: true | { li: number; si: number }) => {
    if (!data || batchLoading || saving) return;
    const base = drafts;
    setBatchLoading(true);
    try {
      const [full, formal] = await Promise.all([fetchProfile(profile), fetchLedgers(profile)]);
      if (activeProfile.current !== profile) return;
      if (full.revision !== formal.revision || JSON.stringify(formal.ledgers) !== JSON.stringify(data.ledgers) ||
          liveDrafts.current !== base) {
        throw new Error("台账或正式版本已变化，重新打开页面后再编排");
      }
      if (combine) setCompose({ base, render: full.parts.render, open: true, selected: combine === true ? undefined : combine });
      else setBatch({ base, render: full.parts.render, open: true });
    } catch (error) {
      if (activeProfile.current === profile) message.warning(humanError(error));
    } finally {
      setBatchLoading(false);
    }
  };

  const save = async (revision?: string) => {
    if (saving) return false;
    try {
      const config = ledgerConfig(drafts);
      setSaving(true);
      if (!data) return false;
      const expectedRevision = revision ?? data.revision;
      const referenceShapeChanged = linkedWorksheetShapeChanged(data.ledgers, drafts) || groupingChanged(data.ledgers, drafts);
      const validateReferences = (render: unknown) => {
        const links = linkedSheets(render, liveBodyDrafts.current, drafts);
        validateLinkedSheetNames(data.ledgers, drafts, links);
        validateGroupingRoutes(drafts, links);
      };
      let savedRender: unknown;
      if (referenceShapeChanged) {
        const current = await fetchProfile(profile);
        if (current.revision !== expectedRevision || activeProfile.current !== profile) {
          throw new Error("正式版本已变化，重新打开报告核对");
        }
        savedRender = current.parts.render;
        validateReferences(savedRender);
      }
      const stillCurrent = () => {
        if (activeProfile.current !== profile || liveDrafts.current !== drafts) return false;
        if (!referenceShapeChanged) return true;
        try {
          validateReferences(savedRender);
          return true;
        } catch {
          return false;
        }
      };
      let operationId = "";
      const r = await confirmAction({
        profile, kind: "ledgers", revision: expectedRevision,
        ledgers: config as Record<string, Record<string, unknown>>,
        ...(pendingHeaders.length ? {headerReviews:headerProofs(drafts)} : {}),
      }, stillCurrent, undefined, id => { operationId = id; });
      if (!r) return false;
      if (appliedProposal.current) {
        const applied = appliedProposal.current;
        traceEvent({
          trace: applied.trace, event: "proposal_saved", proposalId: applied.proposalId,
          stepId: applied.stepId, draftId: applied.draftId, operationId,
        });
        appliedProposal.current = undefined;
      }
      const fresh = await fetchLedgers(profile);
      setData(fresh);
      setDrafts(fresh.ledgers);
      setDirty(false);
      setRecheckingHeaders(false);
      message.success(`已保存 ${r.count} 个台账`);
      return true;
    } catch (e: any) {
      message.error(`保存失败：${e.message}`);
      return false;
    } finally {
      setSaving(false);
    }
  };
  useImperativeHandle(saveRef, () => save);

  const dryRun = async () => {
    if (refreshingData) return;
    dryRequest.current?.abort();
    const request = new AbortController();
    dryRequest.current = request;
    setDrying(true);
    try {
      const result = await dryRunLedgers(profile, ledgerConfig(drafts), 5, request.signal);
      if (dryRequest.current !== request) return;
      setTested({ result, drafts, dataVersion });
      const errCount = result.sheets.filter((x) => x.error || x.columnError).length;
      if (errCount) {
        message.warning(`${errCount} 个工作表取数有问题，见下方结果`);
      }
    } catch (e: any) {
      if (dryRequest.current === request) message.error(`试跑失败：${e.message}`);
    } finally {
      if (dryRequest.current === request) {
        dryRequest.current = null;
        setDrying(false);
      }
    }
  };

  if (loading) {
    return (
      <div className="ledgers-view">
        <Spin />
      </div>
    );
  }

  return (
    <div className="ledgers-view">
      {proposal ? (
        <div className="ledger-proposal">
          <div className="ledger-proposal-head">
            <strong>
              AI 建议{proposal.isNew ? "新增" : "修改"}台账{(!proposal.isNew || manual) && `「${proposal.ledgerKey}」`}
            </strong>
            <span className="ledger-proposal-sub">
              应用到草稿后，点「全部保存」才写入方案
            </span>
          </div>
          <div className="ledger-proposal-body">
            {incoming?.sheets.length ? incoming.sheets.map((sheet, index) => (
              <SheetSummary key={index} sheet={sheet} index={index} />
            )) : <span>{proposal.summary}</span>}
          </div>
          {proposalStale ? (
            <div role="alert" className="ledger-proposal-sub">
              台账草稿或保存版本已经变化，这份建议不能应用。请拒绝后按当前草稿重新生成。
            </div>
          ) : null}
          <div className="ledger-proposal-actions">
            <Button size="small" type="primary" onClick={applyProposal} disabled={proposalStale}>
              应用到草稿
            </Button>
            <Button size="small" onClick={dismissProposal}>
              拒绝
            </Button>
          </div>
        </div>
      ) : null}
      <header className="ledgers-header">
        <div className="ledgers-title-group">
          <h2>台账（XLSX）</h2>
          {(manual || dirty) && <span
            className={"draft-state" + (dirty ? " is-dirty" : "")}
            role="status"
            aria-live="polite"
            title={dirty ? "草稿有未保存的改动，按 Ctrl+S 保存" : "草稿已保存"}
          >
            {dirty ? "未保存" : "已保存"}
          </span>}
        </div>
        <p className="ledgers-sub">
          {manual && `${profile} · `}{drafts.length} 个台账
          <HintIcon
            text={
              <>
                数据和旧方案请从各自的导入入口处理；按样表只设计输出结构。已有方案日常直接预览或生成，不必再匹配表头。
              </>
            }
          />
        </p>
        <div className="ledgers-actions">
          {manual && <Button size="small" icon={<PlusOutlined />} onClick={addLedger}>
            新增台账
          </Button>}
          {manual && <Button size="small" loading={batchLoading} disabled={saving || !drafts.some(l => l.sheets.length)}
            onClick={() => void openBatch()}>批量编排工作表</Button>}
          {manual && <Button ref={headerEntry} size="small" disabled={saving || batchLoading}
            onClick={() => void openHeaderBatch()}>按样表配置输出</Button>}
          {manual && <Button size="small" aria-label="合并工作表" loading={batchLoading} disabled={saving || drafts.reduce((n, l) => n + l.sheets.length, 0) < 2}
            onClick={() => void openBatch(true)}>合并工作表</Button>}
          {manual && batchUndo?.applied === drafts && <Button size="small" disabled={saving} onClick={() => {
            setDrafts(batchUndo.previous);
            setDirty(batchUndo.dirty);
            setBatchUndo(undefined);
          }}>撤销上次批改</Button>}
          {(manual || dirty) && <Button
            size="small"
            icon={<UndoOutlined />}
            danger onClick={confirmReset}
            disabled={!dirty || saving}
          >
            放弃未保存改动
          </Button>}
          <Button
            size="small"
            icon={<PlayCircleOutlined />}
            onClick={dryRun}
            loading={drying}
            disabled={drafts.length === 0 || refreshingData}
          >
            预览整份台账
          </Button>
        </div>
      </header>

      {manual && headerBatch && <LedgerHeaderBatch drafts={headerBatch.base} definitions={definitions} fields={loadFields}
        protectedNames={headerBatch.protectedNames} savedKeys={new Set(data?.ledgers.map(ledger=>ledger.key))} toConfig={ledgerConfig}
        scope={{profile,revision:data?.revision ?? "",dataVersion,disabled:headerBatch.base !== drafts || saving || refreshingData}}
        close={closeHeaderBatch} apply={(candidates,token)=>{
          if (liveDrafts.current !== headerBatch.base || saving || refreshingData) return;
          const next = applyHeaderLedgers(drafts,attachHeaderReview(candidates,token));
          setBatchUndo({previous:drafts,applied:next,dirty});
          setDrafts(next);
          setDirty(true);
          closeHeaderBatch();
        }}/>}
      {manual && pendingHeaders.length > 0 && <div className="dry-run-note">
        <Button size="small" aria-expanded={recheckingHeaders} disabled={saving}
          onClick={()=>setRecheckingHeaders(open=>!open)}>重新核对待保存的批建表（{pendingHeaders.length} 张）</Button>
        {recheckingHeaders && <>
          {pendingHeaders.length > 100 && <Select aria-label="选择要重核的批次" value={activePending} onChange={setPendingGroup}
            options={pendingGroups.map((group,i)=>({value:group.token,label:`批次 ${i+1}（${group.keys.length} 张）`}))}/>}
          {!pendingConfig && <p>有未完成的列或取数设置，请先改正草稿。</p>}
          <LedgerHeaderReviewPanel review={pendingReview} disabled={!pendingConfig || saving || refreshingData}/>
          <Button size="small" disabled={!pendingReview.visible?.headerReviewToken || pendingReview.pending || saving || refreshingData}
            onClick={()=>{
              const token=pendingReview.visible?.headerReviewToken;
              if (token) void pendingReview.run("verify",token).then(result=>{
                if (!result || liveDrafts.current !== drafts) return;
                const selected = new Set(reviewHeaders);
                setDrafts(drafts.map(ledger=>selected.has(ledger) ? attachHeaderReview([ledger],token)[0] : ledger));
                setRecheckingHeaders(false);
              });
            }}>采用新的预检依据</Button>
        </>}
      </div>}
      {manual && batch && <LedgerSheetBatch drafts={batch.base} links={linkedSheets(batch.render, bodyDraftBlocks, drafts)}
        open={batch.open} stale={batch.base !== drafts || saving}
        onClosed={() => setBatch(current => current?.open ? current : undefined)}
        onCancel={() => setBatch({ ...batch, open: false })} onApply={next => {
          if (liveDrafts.current !== batch.base || saving) return;
          setBatchUndo({ previous: drafts, applied: next, dirty });
          setDrafts(next);
          setDirty(true);
          setBatch({ ...batch, open: false });
        }} />}

      {manual && compose && <LedgerComposeEditor drafts={compose.base} links={linkedSheets(compose.render, bodyDraftBlocks, drafts)}
        selected={compose.selected} open={compose.open} stale={compose.base !== drafts || saving}
        onClosed={() => setCompose(current => current?.open ? current : undefined)}
        onClose={() => setCompose({ ...compose, open: false })} onApply={result => {
          if (liveDrafts.current !== compose.base || saving) return;
          if (compose.selected) {
            const { li, si } = compose.selected;
            setDrafts(drafts.map((ledger, i) => i !== li ? ledger : {
              ...ledger, metric: ledger.sheets.length === 1 ? result.metric : ledger.metric,
              sheets: ledger.sheets.map((sheet, j) => j !== si ? sheet : result.sheet),
            }));
          } else {
            let n = 1;
            while (drafts.some(ledger => ledger.key === `工作表合并 ${n}`)) n++;
            setDrafts([...drafts, { key: `工作表合并 ${n}`, metric: result.metric, options: {}, sheets: [result.sheet] }]);
          }
          setDirty(true);
          setCompose({ ...compose, open: false });
        }}/>}
      {manual && transfers && <LedgerTransfers profile={profile} blocked={transfers.blocked || dirty || saving}
        onMoved={async () => {
          const fresh = await fetchLedgers(profile);
          if (activeProfile.current !== profile) return;
          setData(fresh);
          setDrafts(fresh.ledgers);
          setTested(null);
          await transfers.onSaved(profile);
        }} />}

      {stale && (
        <p role="status" className="dry-run-note">
          台账预览已过期。{refreshingData ? "取数完成后可重新预览。" : "请重新预览，核对当前数据。"}
        </p>
      )}
      {dryResult && (
        <section className="dry-run-result">
          <div className="dry-run-head">
            <span>
              整份台账预览 · 每张工作表前 {dryResult.limit} 行
            </span>
            <Button size="small" type="text" onClick={() => setTested(null)}>
              收起
            </Button>
          </div>
          {manual && !saving && !drying && <LedgerScopeBatch sheets={dryResult.sheets} onApply={selected => {
            if (liveDrafts.current !== drafts || liveDryResult.current !== dryResult) return;
            const positions = new Set(selected.map(s => JSON.stringify([s.ledger, s.sheetIndex])));
            const next = drafts.map(ledger => ({
              ...ledger,
              sheets: ledger.sheets.map((sheet, i) => positions.has(JSON.stringify([ledger.key.trim(), i]))
                ? { ...sheet, options: { ...sheet.options, strict_row_source: true, limit_unbounded: true } }
                : sheet),
            }));
            setBatchUndo({ previous: drafts, applied: next, dirty });
            setDrafts(next);
            setDirty(true);
          }}/>}
          {dryResult.sheets.map((sh, i) => (
            <div key={i} className="dry-run-sheet">
              <div className="dry-run-sheet-head">
                <b>{sh.sheetName || `工作表 ${i + 1}`}</b>
                <span className="dry-run-meta">
                  {sh.ledger} · {sh.metric}
                  {typeof sh.totalRows === "number" && ` · 预计写入 ${sh.totalRows} 行`}
                </span>
                {sh.mock && <Tag color="warning">示例数据</Tag>}
              </div>
              {sh.error ? (
                <div className="dry-run-error">{sh.error}</div>
              ) : (
                <>
                  {sh.mock && sh.mockReason && (
                    <div className="dry-run-note">{sh.mockReason}</div>
                  )}
                  {sh.scopeNote && <div className="dry-run-note">{sh.scopeNote}</div>}
                  <LedgerScopeReview sheet={sh} onChange={!manual || sh.mock || saving || drying ? undefined : (check, candidate) => {
                    if (liveDrafts.current !== drafts || liveDryResult.current !== dryResult || sh.sheetIndex == null ||
                        !check.candidates.includes(candidate)) return;
                    const li = drafts.findIndex(l => l.key.trim() === sh.ledger);
                    const sheet = drafts[li]?.sheets[sh.sheetIndex];
                    if (!sheet) return;
                    const ci = sheet.columns.map((col, index) => ({ col, index })).filter(c => c.col.key.trim())
                      [check.column - 1]?.index;
                    if (ci == null || sheet.columns[ci].key.trim() !== check.key) return;
                    patchColumn(li, sh.sheetIndex, ci, { key: candidate });
                  }}/>
                  <table className="dry-run-table">
                    <thead>
                      <tr>
                        {(sh.header || []).map((h, j) => (
                          <th key={j}>{h}</th>
                        ))}
                      </tr>
                    </thead>
                    <tbody>
                      {(sh.rows || []).map((row, r) => (
                        <tr key={r}>
                          {row.map((cell, c) => (
                            <td key={c}>{String(cell ?? "")}</td>
                          ))}
                        </tr>
                      ))}
                    </tbody>
                  </table>
                  {sh.truncated && (
                    <div className="dry-run-more">
                      这只是前 {dryResult.limit} 行的预览；正式写入按工作表和指标范围，不代表业务全量。
                    </div>
                  )}
                </>
              )}
            </div>
          ))}
        </section>
      )}

      {!manual ? (
        drafts.length ? <div className="ledger-overview">
          {drafts.map((ledger, i) => (
            <section key={i}>
              <h3>{ledger.sheets.length === 1 ? `台账 ${i + 1}` : ledger.key || "未命名台账"}</h3>
              {ledger.sheets.map((sheet, j) => (
                <SheetSummary key={j} sheet={sheet} index={j} />
              ))}
            </section>
          ))}
        </div> : <Empty description="尚无台账，可在 AI 对话中提出制表需求。" />
      ) : drafts.length === 0 ? (
        <Empty
          description={
            <span>
              <b>{profile}</b> 没有配置台账
              <br />
              <HintIcon
                text={
                  <>
                    台账和正文是分开配置的：正文管报告里的章节，台账管导出的 Excel 表格。
                    点上面的「新增台账」加一个。
                  </>
                }
              />
            </span>
          }
        />
      ) : (
        <div className="ledgers-list">
          {drafts.map((l, li) => (
            <section key={li} className="ledger-card" aria-label={`台账 ${l.key.trim() || `第 ${li + 1} 个`}`}>
              <div className="ledger-head">
                <span className="ledger-level" aria-hidden="true">台账</span>
                {renaming === li ? (
                  <Input
                    size="small"
                    autoFocus
                    className="ledger-key-input"
                    defaultValue={l.key}
                    aria-label="台账名"
                    onBlur={(e) => commitRename(li, e.target.value)}
                    onKeyDown={(e) => {
                      if (e.key === "Enter") commitRename(li, (e.target as HTMLInputElement).value);
                      else if (e.key === "Escape") setRenaming(null);
                    }}
                  />
                ) : (
                  <>
                    <span className="ledger-key-label" title="台账名只在本方案的配置里用，用来区分不同台账；Excel 里的工作表名由下面的「工作表名」决定">
                      {l.key}
                    </span>
                    <Button
                      size="small"
                      type="text"
                      aria-label="改台账名"
                      onClick={() => setRenaming(li)}
                    >
                      改名
                    </Button>
                  </>
                )}
                {l.sheets.length > 0 && l.sheets.every(s => "compose" in s.options) ? <Tag>多表合并</Tag>
                  : compact && active.li !== li ? <span className="ledger-cols-hint">
                    {metrics.find(metric => metric.id === l.metric)?.title || l.metric || "未选择指标"}
                  </span> : <Select
                  size="small"
                  className="ledger-metric-select"
                  value={l.metric || undefined}
                  onChange={(v) => patchLedger(li, { metric: v })}
                  options={metricOptions}
                  placeholder="选指标"
                  showSearch
                  optionFilterProp="search"
                  optionRender={(option) => (
                    <div title={String(option.data.title ?? "")}>{option.data.label}</div>
                  )}
                  style={{ minWidth: 180 }}
                />}
                <span className="ledger-sheet-count">{l.sheets.length} 个工作表</span>
                <Button
                  size="small"
                  danger
                  type="text"
                  className="ledger-icon-btn"
                  icon={<DeleteOutlined />}
                  aria-label={`删除台账 ${l.key.trim() || "（未命名）"}`}
                  title={`删除台账 ${l.key.trim() || "（未命名）"}`}
                  onClick={() => removeLedger(li)}
                />
              </div>

              {l.sheets.map((s, si) => {
                const slot = `${li}:${si}`;
                if (compact && (active.li !== li || active.si !== si)) {
                  return <div key={si} className="ledger-sheet ledger-sheet-collapsed">
                    <SheetSummary sheet={s} index={si} />
                    <Button type="link" size="small" aria-expanded={false}
                      onClick={() => selectSheet(li, si)}>编辑工作表 {s.sheetName || si + 1}</Button>
                  </div>;
                }
                if ("compose" in s.options) {
                  const c = compositionOf(s);
                  return <div key={si} className="ledger-sheet" data-ledger-edit={slot} role="group" aria-label={`合并表：${s.sheetName}`}>
                    <SheetSummary sheet={s} index={si}/>
                    <p className="dry-run-meta">{c
                      ? `来源：${c.sources.join("、")} · ${c.duplicates === "exact" ? "按整行值和类型去重" : "保留重行"}`
                      : "原合并配置格式无效，请重新核对"}</p>
                    <div className="ledger-actions">
                      <Button size="small" disabled={saving || batchLoading} onClick={() => void openBatch({ li, si })}>编辑合并设置</Button>
                      <Button size="small" loading={drying} disabled={refreshingData} onClick={dryRun}>预览合并表</Button>
                      <Button size="small" danger onClick={() => l.sheets.length === 1 ? removeLedger(li) : removeSheet(li, si)}>删除合并表</Button>
                    </div>
                    <SheetPreviewTable ledger={l} sheet={s} sheetIndex={si} dryResult={dryResult} stale={stale}/>
                  </div>;
                }
                const order = s.options.table_order as { key?: string; direction?: "asc" | "desc" } | undefined;
                const orderKeys = [...new Set([...s.columns.map(c => c.key).filter(Boolean), ...(order?.key ? [order.key] : [])])];
                const setOrder = (table_order?: { key: string; direction: "asc" | "desc" }) => {
                  const options = { ...s.options };
                  if (table_order) options.table_order = table_order;
                  else options.table_order = null;
                  patchSheet(li, si, { options });
                };
                const sheetNo = l.sheets.length === 1 ? "工作表" : `工作表 ${si + 1}/${l.sheets.length}`;
                return (
                <div key={si} className="ledger-sheet" data-ledger-edit={slot} role="group" aria-label={`${sheetNo}：${s.sheetName.trim() || `Sheet${si + 1}`}`}>
                  <div className="ledger-sheet-head">
                    <span className="ledger-level" aria-hidden="true">{sheetNo}</span>
                    <Input
                      size="small"
                      className="ledger-sheet-name-input"
                      value={s.sheetName}
                      aria-label={`${sheetNo} 工作表名`}
                      onChange={(e) => patchSheet(li, si, { sheetName: e.target.value })}
                      placeholder="工作表名"
                    />
                    <span className="ledger-rows">
                      数据来源{" "}
                      <Input
                        size="small"
                        style={{ width: 110 }}
                        value={s.rows}
                        onChange={(e) => patchSheet(li, si, { rows: e.target.value })}
                        placeholder="如 items"
                        title="取指标结果里的哪一段：选了指标后，点下面的「选择指标字段」会列出来，点一下就能选"
                      />
                    </span>
                    <Button
                      size="small"
                      type="text"
                      danger
                      className="ledger-icon-btn"
                      icon={<DeleteOutlined />}
                      aria-label={`删除工作表 ${s.sheetName.trim() || `Sheet${si + 1}`}`}
                      title={`删除工作表 ${s.sheetName.trim() || `Sheet${si + 1}`}`}
                      onClick={() => removeSheet(li, si)}
                    />
                  </div>

                  {s.options.table_display === true && <div className="ledger-cols-head">
                    <label>排序列{" "}
                      <Select size="small" aria-label={`${sheetNo} 排序列`} value={order?.key || ""}
                        options={[{ value: "", label: "数据原序" }, ...orderKeys.map(value => ({
                          value, label: s.columns.find(c => c.key === value)?.label || value,
                        }))]} onChange={key => setOrder(key ? { key, direction: order?.direction || "desc" } : undefined)} />
                    </label>
                    <label>排序方向{" "}
                      <Select size="small" aria-label={`${sheetNo} 排序方向`} value={order?.direction || "desc"}
                        options={[{ value: "desc", label: "降序" }, { value: "asc", label: "升序" }]}
                        disabled={!order?.key} onChange={direction => {
                          if (order?.key) setOrder({ key: order.key, direction });
                        }} />
                    </label>
                  </div>}
                  {!s.options.nested && <div className="ledger-cols-head">
                    <label>
                      导出范围{" "}
                      <Select size="small" aria-label={`${sheetNo} 导出范围`}
                        value={s.options.limit_unbounded === true ? "all" : "limited"}
                        options={[{ value: "limited", label: "前 N 行" }, { value: "all", label: "全部返回行" }]}
                        onChange={mode => patchSheet(li, si, { options: { ...s.options,
                          strict_row_source: true, limit_unbounded: mode === "all" } })}/>
                    </label>
                    {s.options.limit_unbounded !== true && <InputNumber size="small" min={1}
                      max={MAX_EXCEL_DATA_ROWS} precision={0} aria-label={`${sheetNo} 导出前几行`}
                      placeholder={s.options.table_display === true ? "原默认范围" : undefined}
                      value={s.options.table_display === true && s.options.limit === undefined
                        ? null : Number(s.options.limit ?? DEFAULT_SHEET_ROWS)}
                      onChange={n => { if (n != null) patchSheet(li, si, { options: { ...s.options,
                        strict_row_source: true, limit: n } }); }}/>}
                    <span className="ledger-cols-hint">独立于正文。全部返回行仍受指标范围限制。</span>
                  </div>}

                  <div className="ledger-cols-head">
                    <label>
                      每张表最多数据行{" "}
                      <InputNumber size="small" min={1} max={MAX_EXCEL_DATA_ROWS} precision={0}
                        aria-label={`${sheetNo} 每张表最多数据行`} placeholder="Excel 上限"
                        value={typeof s.options.page_rows === "number" ? s.options.page_rows : null}
                        onChange={page_rows => {
                          const options = { ...s.options };
                          if (page_rows == null) delete options.page_rows;
                          else options.page_rows = page_rows;
                          patchSheet(li, si, { options });
                        }}/>
                    </label>
                    <span className="ledger-cols-hint">超过后依序写进续表，不减少导出的总行数。</span>
                    <LedgerReconciliation sheet={s} actualMetric={l.metric} definitions={definitions} disabled={saving}
                      tables={drafts.flatMap((ledger,i)=>ledger.sheets.flatMap((other,j)=>{
                        if ((i===li&&j===si) || !other.rows.trim() ||
                            ["nested","compose","group_by","table_display"].some(k=>k in other.options)) return [];
                        const id=other.options.reconciliation_id;
                        const def=definitions[ledger.metric];
                        const keys=other.columns.filter(c=>c.key.trim()&&other.columns.filter(x=>x.key.trim()===c.key.trim()).length===1);
                        const eligible=def?.module==="auxiliary_evidence" && !!def.evidence_source &&
                          (def.scope??"default")==="default" && !("row_filter" in other.options) &&
                          ["period","region"].every(k=>keys.some(c=>c.key===k));
                        const controls=!eligible ? [] : def.evidence_mode==="personnel" && other.rows==="rows" ? ["people"]
                            : def.evidence_mode==="feedback" && other.rows==="receipt_rows" ? ["feedback_count","receipts","pending"] : [];
                        return [{value:typeof id==="string"?id:checkSlot(i,j),label:other.sheetName || ledger.key, metric:ledger.metric,
                          keys, controls:controls.filter(k=>keys.some(c=>c.key===k))}];
                      }))}
                      onChange={rules=>applyChecks(li,si,rules)} />
                  </div>

                  <LedgerBusinessFields sheet={s} disabled={saving}
                    onChange={business_directory=>patchSheet(li,si,{options:{business_directory}})}
                    onIntro={worksheet_intro=>patchSheet(li,si,{options:{worksheet_intro}})} />
                  <LedgerGroupField sheet={s} label={`${sheetNo} 按列拆工作表`} disabled={saving}
                    onChange={key => {
                      const options = { ...s.options };
                      if (key === undefined) delete options.group_by;
                      else options.group_by = key;
                      patchSheet(li, si, { options });
                    }} />

                  {(!s.options.nested || "row_filter" in s.options) && <LedgerRowFilter
                    sheet={s} metric={l.metric} load={loadFields} disabled={saving}
                    apply={(base, rule) => changeSheetFilter(li, si, base, rule)} />}

                  {l.metric && (
                    <LedgerFields
                      key={l.metric}
                      metric={l.metric}
                      profile={profile} definition={definitions[l.metric]} dataVersion={dataVersion} suspended={!visible || refreshingData}
                      modelRequired={modules.find(module => module.name === definitions[l.metric]?.module)?.requires_llm}
                      load={loadFields}
                      sheet={s}
                      patch={(changes) => patchSheet(li, si, changes)}
                    />
                  )}
                  <div className="ledger-cols-head">
                    <span className="ledger-level" aria-hidden="true">列定义</span>
                    <span className="ledger-cols-count">{s.columns.length} 列</span>
                    <span className="ledger-cols-hint">字段键从上方勾选自动填；改显示名称只影响表头</span>
                  </div>
                  <table className="ledger-cols" aria-label={`列定义（${s.columns.length} 列）`}>
                    <thead>
                      <tr>
                        <th>对应字段</th>
                        <th>显示名称</th>
                        <th>显示格式</th>
                        <th>业务说明</th>
                        <th className="ledger-move">
                          <span className="sr-only">调整顺序</span>
                        </th>
                      </tr>
                    </thead>
                    <tbody>
                      {s.columns.map((c, ci) => (
                        <tr key={ci}>
                          <td>
                            <Input
                              size="small"
                              value={c.key}
                              onChange={(e) => patchColumn(li, si, ci, { key: e.target.value })}
                              placeholder="如 count"
                              title="指标结果里的字段键名；从上面勾选会自动填"
                            />
                          </td>
                          <td>
                            <Input
                              size="small"
                              value={c.label}
                              onChange={(e) => patchColumn(li, si, ci, { label: e.target.value })}
                              placeholder={COLUMN_KEY_LABELS[c.key.trim()] ? `默认 ${COLUMN_KEY_LABELS[c.key.trim()]}` : "如 借阅量"}
                            />
                          </td>
                          <td>
                            <ColumnNumberDisplay title={`台账列格式 · ${s.sheetName} · ${c.label || c.key || ci+1}`}
                              value={c.options.number_display as ColumnDisplay | undefined} policy={display}
                              metric={l.metric} legacy={typeof c.options.format === "string" ? c.options.format : undefined}
                              onChange={number_display => {
                                const options = {...c.options};
                                if (number_display) options.number_display = number_display;
                                else delete options.number_display;
                                patchColumn(li, si, ci, {options});
                              }} />
                          </td>
                          <td>
                            {!s.options.nested && <Input size="small"
                              aria-label={`${s.sheetName || sheetNo} · ${c.label || c.key || ci + 1} · 业务说明`}
                              value={typeof c.options.note === "string" ? c.options.note : ""}
                              maxLength={240} placeholder="写入 Excel 表头批注"
                              onChange={e => {
                                const options = { ...c.options };
                                if (e.target.value) options.note = e.target.value;
                                else delete options.note;
                                patchColumn(li, si, ci, { options });
                              }}/>}
                          </td>
                          <td className="ledger-move">
                            {([-1, 1] as const).map(step => (
                              <Button key={step} size="small" type="text"
                                aria-label={(step < 0 ? "上移 " : "下移 ") + (c.label || c.key)}
                                disabled={ci + step < 0 || ci + step >= s.columns.length}
                                icon={step < 0 ? <ArrowUpOutlined /> : <ArrowDownOutlined />}
                                onClick={() => {
                                  const columns = s.columns.slice();
                                  [columns[ci], columns[ci + step]] = [columns[ci + step], columns[ci]];
                                  patchSheet(li, si, {columns});
                                }} />
                            ))}
                            <Button
                              size="small"
                              type="text"
                              danger
                              className="ledger-icon-btn"
                              icon={<DeleteOutlined />}
                              aria-label={`删除列 ${c.label.trim() || c.key.trim() || "（未命名）"}`}
                              title={`删除列 ${c.label.trim() || c.key.trim() || "（未命名）"}`}
                              onClick={() => removeColumn(li, si, ci)}
                            />
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                  <div className="ledger-sheet-foot">
                    <Button
                      size="small"
                      type="text"
                      icon={<PlusOutlined />}
                      onClick={() => addColumn(li, si)}
                    >
                      加一列
                    </Button>
                    <Button
                      size="small"
                      type="text"
                      icon={<PlayCircleOutlined />}
                      loading={drying}
                      disabled={refreshingData}
                      onClick={dryRun}
                    >
                      看这张表长什么样
                    </Button>
                  </div>
                  <SheetPreviewTable
                    ledger={l}
                    sheet={s}
                    sheetIndex={si}
                    dryResult={dryResult}
                    stale={stale}
                  />
                </div>
                );
              })}

              <div className="ledger-card-foot">
                {!l.sheets.some(s => "compose" in s.options) &&
                  <Button size="small" type="text" icon={<PlusOutlined />} onClick={() => addSheet(li)}>
                    加一个工作表
                  </Button>}
                {!l.metric && (
                  <Tag color="warning" className="ledger-warn">
                    请先选择指标
                  </Tag>
                )}
              </div>
            </section>
          ))}
        </div>
      )}
    </div>
  );
}
