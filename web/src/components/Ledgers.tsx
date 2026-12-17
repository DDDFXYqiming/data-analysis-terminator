import { useEffect, useLayoutEffect, useImperativeHandle, useMemo, useRef, useState } from "react";
import { Button, Empty, Input, Modal, Select, Spin, Tag, message } from "antd";
import {
  DeleteOutlined,
  PlusOutlined,
  UndoOutlined,
  PlayCircleOutlined,
} from "@ant-design/icons";
import { confirmAction } from "../operations";
import { traceEvent, type ChatTrace } from "../chat/telemetry";
import { fetchLedgers, fetchOpeningLedgers, dryRunLedgers } from "../api";
import type { LedgersResult, Ledger, LedgerSheet, LedgerColumn } from "../api";
import { HintIcon } from "./HintIcon";
import { metricOptions as metricSelectOptions } from "../metricLabels";
import { COLUMN_KEY_LABELS, columnLabelFor } from "../ledgerLabels";

import LedgerFields, { createFieldLoader } from "./LedgerFields";
import { ArrowDownOutlined, ArrowUpOutlined } from "@ant-design/icons";

export type LedgerDraftSnapshot = {
  profile: string;
  status: "loading" | "ready" | "invalid";
  revision?: string;
  dirty?: boolean;
  text?: string;
};

function ledgerConfig(drafts: Ledger[]): Record<string, unknown> {
  const entries = new Map<string, unknown>();
  for (const ledger of drafts) {
    const key = ledger.key.trim();
    if (!key) throw new Error("台账名不能为空");
    if (entries.has(key)) throw new Error(`台账名「${key}」重复`);
    for (const sheet of ledger.sheets) {
      if (!sheet.rows.trim()) throw new Error(`请为「${sheet.sheetName || key}」选择取数来源`);
      if (!sheet.columns.some(c => c.key.trim())) throw new Error(`请为「${sheet.sheetName || key}」至少选择一列`);
      if (sheet.columns.some(c => c.label.trim() && !c.key.trim())) throw new Error(`「${sheet.sheetName || key}」中有列名缺少列键`);
    }
    entries.set(key, {
      ...ledger.options,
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
            // #29：没填显示名称时用中文默认名（数量 / 占比(%)…），不要回退成 count 这种键名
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
  return { sheetName, rows: "", columns: [blankColumn()], options: {} };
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
        .map((c) => ({
          key: String(c.key ?? ""),
          label: String(c.label ?? ""),
          options: (c.options as Record<string, unknown>) ?? {},
        }));
      return {
        sheetName: String(s.sheet_name ?? s.sheetName ?? `Sheet${i + 1}`),
        rows: String(s.rows ?? ""),
        columns: columns.length ? columns : [blankColumn()],
        options: (s.options as Record<string, unknown>) ?? {},
      };
    });
  const { metric, sheets: _drop, ...rest } = config;
  return {
    key,
    metric: String(metric ?? ""),
    // 其余顶层键（chart / title 等）原样留着，别把不认识的配置吃掉
    options: rest,
    sheets: sheets.length ? sheets : [blankSheet("Sheet1")],
  };
}

/**
 * #31：一张工作表「长什么样」的就地预览。
 *
 * 试跑结果里每张表用 `ledger` + `sheetName` 定位 —— 与卡片上正在编辑的那一行对应。
 * 表头用**显示名**（用户配的就是它），不拿原始字段名糊上去：预览的意义是提前看见导出长什么样。
 * 没有试跑结果时给一句「还没试跑」，不编数据。
 */
function SheetPreviewTable({
  ledger,
  sheet,
  dryResult,
  stale,
}: {
  ledger: Ledger;
  sheet: LedgerSheet;
  dryResult: Awaited<ReturnType<typeof dryRunLedgers>> | null;
  /** 试跑之后又改过配置：结果还留着，但要说明它不是这一版的 */
  stale?: boolean;
}) {
  if (!dryResult) {
    return (
      <div className="sheet-preview-empty">
        点「看这张表长什么样」，按当前列定义取一次数，看看导出后的样子。
      </div>
    );
  }
  const mine = dryResult.sheets.find(
    (sh) => sh.ledger === ledger.key && (sh.sheetName ?? "") === (sheet.sheetName ?? ""),
  );
  if (!mine) {
    return <div className="sheet-preview-empty">试跑结果里没有这张表（可能刚重命名，再点一次）。</div>;
  }
  if (mine.error) {
    return <div className="sheet-preview-error">这张表取不到数：{mine.error}</div>;
  }
  /* 表头改成显示名：没填显示名的那一列退回原字段名，并提示缺显示名 */
  const labels = (mine.header ?? []).map((h, i) => {
    const col = sheet.columns.find((c) => c.key === h) ?? sheet.columns[i];
    const label = String(col?.label ?? "").trim();
    return label || h;
  });
  const unnamed = (mine.header ?? []).filter((h, i) => {
    const col = sheet.columns.find((c) => c.key === h) ?? sheet.columns[i];
    /* #29：已知键（count→数量）保存时会自动补中文名，不算「没填显示名」 */
    const key = String(col?.key ?? "").trim();
    return !String(col?.label ?? "").trim() && columnLabelFor(key) === key;
  });
  return (
    <div className="sheet-preview">
      <div className="sheet-preview-head">
        <span>
          导出预览 · 前 {mine.rows?.length ?? 0} 行
          {typeof mine.totalRows === "number" && ` · 共 ${mine.totalRows} 行`}
        </span>
        {mine.mock && <Tag color="warning">示例数据</Tag>}
        {stale && <Tag>配置已改，点上面的按钮重新取一次</Tag>}
      </div>
      {mine.mock && mine.mockReason && (
        <div className="sheet-preview-note">{mine.mockReason}</div>
      )}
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
  proposal,
  onProposalDone,
  snapshotRef,
}: {
  manual: boolean;
  initialDraft?: Ledger[];
  onDraftState: (state: { dirty: boolean; saving: boolean; loading?: boolean; value?: Ledger[] }) => void;
  saveRef: React.Ref<(revision?: string) => Promise<boolean>>;
  profile: string;
  definitions: Record<string, Record<string, unknown>>;
  /** 当前 profile 的指标清单，用于「指标」下拉（与 Inspector 同源） */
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
  /** 建议处理完（应用或丢弃）后通知外层清掉，避免重复提示 */
  onProposalDone?: () => void;
  snapshotRef: React.MutableRefObject<LedgerDraftSnapshot>;
}) {
  const activeProfile = useRef(profile);
  activeProfile.current = profile;
  const appliedProposal = useRef<{ proposalId: string; stepId?: string; trace?: ChatTrace; draftId: string } | undefined>(undefined);
  useEffect(() => {
    activeProfile.current = profile;
    return () => { activeProfile.current = ""; };
  }, [profile]);
  const [data, setData] = useState<LedgersResult | null>(null);
  const [drafts, setDrafts] = useState<Ledger[]>([]);
  const [loading, setLoading] = useState(false);
  const [loadFailed, setLoadFailed] = useState(false);
  const [saving, setSaving] = useState(false);
  /** 试跑结果—— 按台账配置真取一次数，回前几行 */
  const [dryResult, setDryResult] = useState<Awaited<ReturnType<typeof dryRunLedgers>> | null>(null);
  const [drying, setDrying] = useState(false);
  const [dirty, setDirty] = useState(false);
  const loadFields = useMemo(() => createFieldLoader(profile, definitions), [profile, definitions]);
  const [testedDraft, setTestedDraft] = useState<Ledger[]>();
  /** #28：台账名默认自动生成，只有点「改名」才展开输入框 */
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

  /* #25：台账的「选指标」原来也是 `id · module` 拼接，和属性面板同一处毛病 */
  const metricOptions = useMemo(() => metricSelectOptions(metrics), [metrics]);

  /** 改一个台账的某个字段。只碰这一层，别的台账不动。 */
  const patchLedger = (li: number, patch: Partial<Ledger>) => {
    setDrafts((prev) => prev.map((l, i) => (i === li ? { ...l, ...patch } : l)));
    setDirty(true);
  };

  const patchSheet = (li: number, si: number, patch: Partial<LedgerSheet>) => {
    setDrafts((prev) =>
      prev.map((l, i) =>
        i === li
          ? { ...l, sheets: l.sheets.map((s, j) => (j === si ? { ...s, ...patch } : s)) }
          : l
      )
    );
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
    setDirty(true);
  };

  /** #28：改名提交：不许空、不许重名 */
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
        setDirty(true);
      },
    });
  };

  const addSheet = (li: number) => {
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
  let proposalStale = false;
  if (proposal?.baseText != null) {
    try {
      proposalStale = !data || JSON.stringify(ledgerConfig(drafts)) !== proposal.baseText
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
      if (at < 0) return [...prev, incoming];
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
    setDirty(false);
  };

  const save = async (revision?: string) => {
    if (saving) return false;
    try {
      const config = ledgerConfig(drafts);
      setSaving(true);
      if (!data) return false;
      let operationId = "";
      const r = await confirmAction({
        profile, kind: "ledgers", revision: revision ?? data.revision,
        ledgers: config as Record<string, Record<string, unknown>>,
      }, () => activeProfile.current === profile, undefined, id => { operationId = id; });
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

  /**
   * 试跑：按当前草稿跑一遍取数。
   *
   * 台账的列绑定（`rows` 取哪个数组、`columns` 取哪些字段）对不对，
   * 光看配置看不出来 —— 得真拿到数据。这个按钮就是干这个的，
   * 不用先保存。
   */
  const dryRun = async () => {
    setDrying(true);
    try {
      const r = await dryRunLedgers(profile, ledgerConfig(drafts) as Record<string, unknown>, 5);
      setTestedDraft(drafts);
      setDryResult(r);
      const errCount = r.sheets.filter((x) => x.error).length;
      if (errCount) {
        message.warning(`${errCount} 个工作表取数有问题，见下方结果`);
      }
    } catch (e: any) {
      message.error(`试跑失败：${e.message}`);
      setDryResult(null);
    } finally {
      setDrying(false);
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
          {/* #70：草稿保存态用标题旁的小字，和正文/数据结构标题旁同一套 */}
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
                这里配的是<b>怎么出表</b>，不是数据本身。真实内容要跑完报告链才生成。
              </>
            }
          />
        </p>
        <div className="ledgers-actions">
          {manual && <Button size="small" icon={<PlusOutlined />} onClick={addLedger}>
            新增台账
          </Button>}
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
            disabled={drafts.length === 0}
          >
            预览整份台账
          </Button>
        </div>
      </header>

      {/*
        试跑结果。
        每个 sheet 一张小卡：表头 + 前 5 行 + 总数。数据源不可达时明确标 mock，
        别让人把这几行当成真实台账。
      */}
      {dryResult && testedDraft === drafts && (
        <section className="dry-run-result">
          <div className="dry-run-head">
            <span>
              整份台账预览 · 每张工作表前 {dryResult.limit} 行
            </span>
            <Button size="small" type="text" onClick={() => setDryResult(null)}>
              收起
            </Button>
          </div>
          {dryResult.sheets.map((sh, i) => (
            <div key={i} className="dry-run-sheet">
              <div className="dry-run-sheet-head">
                <b>{sh.sheetName || `工作表 ${i + 1}`}</b>
                <span className="dry-run-meta">
                  {sh.ledger} · {sh.metric}
                  {typeof sh.totalRows === "number" && ` · 共 ${sh.totalRows} 行`}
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
                      只显示前 {dryResult.limit} 行，完整内容生成 xlsx 时才是全部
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
                {/* #28：台账名是配置里的内部标识，自动生成就行；不再摆一个输入框让用户填。
                    需要改名时用右边的「改名」按钮。 */}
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
                <Select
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
                />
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
                const sheetNo = l.sheets.length === 1 ? "工作表" : `工作表 ${si + 1}/${l.sheets.length}`;
                return (
                <div key={si} className="ledger-sheet" role="group" aria-label={`${sheetNo}：${s.sheetName.trim() || `Sheet${si + 1}`}`}>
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

                  {l.metric && (
                    <LedgerFields
                      key={l.metric}
                      metric={l.metric}
                      auto={data?.ledgers[li]?.metric !== l.metric || !data?.ledgers[li]?.sheets[si]}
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
                    {/* #31：改完列定义就能看见这张表长什么样，不用先保存、也不用去顶部点试跑 */}
                    <Button
                      size="small"
                      type="text"
                      icon={<PlayCircleOutlined />}
                      loading={drying}
                      onClick={() => dryRun()}
                    >
                      看这张表长什么样
                    </Button>
                  </div>
                  <SheetPreviewTable
                    ledger={l}
                    sheet={s}
                    dryResult={dryResult}
                    stale={testedDraft !== drafts}
                  />
                </div>
                );
              })}

              <div className="ledger-card-foot">
                <Button size="small" type="text" icon={<PlusOutlined />} onClick={() => addSheet(li)}>
                  加一个工作表
                </Button>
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
