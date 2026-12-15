import { useCallback, useLayoutEffect, useMemo, useRef, useState } from "react";

import type { DraftSnapshot, OpSource, PendingChange } from "./useDraftOps";
import { confirmAction } from "./operations";
import { useDraftOps } from "./useDraftOps";
import { message, Modal } from "antd";
import { fetchPreview, fetchProfile, humanError, previewMetric, saveGroupField, saveProfile } from "./api";
import { chartAvailability, chartShapes, chartToTablePatch, tableToChartPatch, type ChartShape } from "./chartCapabilities";
import type { Block, BlockData, Chapter, MetricPreviewResult, ReportPreview, Section } from "./types";
import { blockId, patchBlock, type useEditorSelection } from "./useEditorSelection";
import type { useProfile } from "./useProfile";
import { TrialResultView } from "./components/TrialResultView";
import { LLMPreviewScope } from "./components/LLMPreviewScope";

function realData(value: unknown): value is BlockData {
  return !!value && typeof value === "object" && !Array.isArray(value)
    && !("mock" in value && value.mock === true)
    && !("derived" in value && value.derived === true)
    && !("_error" in value);
}

function trialData(result: MetricPreviewResult): BlockData | null {
  return result.mock === false && realData(result.data) ? result.data : null;
}

function fillBlock(block: Block, data: BlockData): Block {
  return patchBlock(block, { data, sample: false });
}

/**
 * 块的保存形状：剥掉运行时数据，只留 type / metric，config 展开回块自身。
 *
 * 写盘和「刚存进去的那笔改动是不是还一模一样」都按这个形状比 ——
 * 取数回填只换 `data`，不该让一笔已经存过的差量重新变成「未保存」。
 */
function savedBlockShape(block: Block): Record<string, unknown> {
  const { data: _data, config, type, metric, children: _children, ...rest } = block as any;
  const out: Record<string, unknown> = { type };
  if (metric) out.metric = metric;
  const saved = { ...(rest || {}), ...(config || {}) };
  const nested = Array.isArray((block as any).children)
    ? (block as any).children
    : type === "row" && Array.isArray(saved.blocks) ? saved.blocks : [];
  delete saved.sample;
  delete saved.blocks;
  delete saved.ratios;
  Object.assign(out, saved);
  if (type === "row") {
    out.ratios = Array.isArray(config?.ratios) ? config.ratios : (rest as any).ratios ?? [];
    out.blocks = nested.map((child: any) =>
      child && typeof child === "object" && "config" in child
        ? savedBlockShape(child as Block)
        : { ...(child || {}) },
    );
  }
  delete out.sample;
  return out;
}

function restoredChild(raw: any, payload: any): Block {
  const { type = "text", metric = "", data: _data, sample, ...config } = raw || {};
  return {
    type: String(type),
    metric: String(metric || ""),
    config,
    data: payload?.data ?? null,
    ...(sample === true ? { sample: true } : {}),
  };
}

/** 草稿相等判断。都是 JSON 可序列化的普通对象，深比一份就够。 */
function sameDraft(a: unknown, b: unknown): boolean {
  return JSON.stringify(a) === JSON.stringify(b);
}

/**
 * 接受一项 AI 改动后该把用户带到哪（issue #9）。
 *
 * 用户点了「接受」，画布如果停在原来的小节，他看到的是「什么都没发生」。
 * 这里从 PendingChange 的 kind + targetId 推出要定位的落脚点：
 *   - sectionId：目标小节 id（拿得到就切过去）
 *   - blockIndex：目标块在节内的下标（拿得到就滚过去 + 短暂高亮）
 *
 * targetId 是各 propose 自己定的格式，这里只是**读**它们，不改格式：
 *   addBlock        → sectionId
 *   updateBlock/moveBlock/duplicateBlock → `${sectionId}:${index}`（index 是 0-based）
 *   renameNode      → `sec:${chapterId}:${sectionId}` 或 `ch:${chapterId}`
 *   addSection      → `${chapterId}:${id}`
 *   deleteChapter   → chapterId（被删了，没有可去的目标）
 *   deleteSection   → `${chapterId}:${sectionId}`（同上）
 *   reorder(sections) → `sections:${chapterId}`
 */
export type LocateTarget = { sectionId: string | null; blockIndex: number | null };

/** 从若干条待审项里挑第一个能定位的落脚点。 */
export function locateOf(items: PendingChange[]): LocateTarget | null {
  for (const it of items) {
    const t = it.targetId ?? "";
    if (it.kind === "deleteChapter" || it.kind === "deleteSection") continue;
    if (it.kind === "addBlock") {
      if (t) return { sectionId: t, blockIndex: null };
      continue;
    }
    if (it.kind === "updateBlock" || it.kind === "moveBlock" || it.kind === "duplicateBlock") {
      const cut = t.lastIndexOf(":");
      if (cut > 0) {
        const idx = Number(t.slice(cut + 1));
        return { sectionId: t.slice(0, cut), blockIndex: Number.isFinite(idx) ? idx : null };
      }
      continue;
    }
    if (it.kind === "renameNode") {
      // `sec:${chapterId}:${sectionId}` 或 `ch:${chapterId}`
      const parts = t.split(":");
      if (parts[0] === "sec" && parts.length >= 3) {
        return { sectionId: parts.slice(2).join(":"), blockIndex: null };
      }
      continue;
    }
    if (it.kind === "addSection") {
      const cut = t.indexOf(":");
      if (cut > 0) return { sectionId: t.slice(cut + 1), blockIndex: null };
      continue;
    }
    if (it.kind === "reorder" && t.startsWith("sections:")) {
      continue; // 章节顺序变了，没有单块落脚点
    }
  }
  return null;
}

type NewSection = Pick<Section, "id" | "title">;
type NewChapter = Pick<Chapter, "id" | "number" | "title"> & { sections: NewSection[] };

export function useEditorStructure(
  source: ReturnType<typeof useProfile>,
  selection: ReturnType<typeof useEditorSelection>,
  run: { running: boolean; resetRunState: () => void },
  chatBusy: boolean,
  conversation: string,
) {
  const { profile, currentProfile, preview, setPreview, loading, metricDefs, applyProfileMetrics, clearMetrics, mockPreview,
    refreshRealPreview, rememberRealPreview, invalidateRealPreview } = source;
  const { activeSection, selected, dispatch, selectBlock } = selection;
  const { running, resetRunState } = run;
  const [saving, setSaving] = useState(false);
  const [trialBusy, setTrialBusy] = useState(false);
  /**
   * 接受 AI 改动后要去的位置（issue #9）。每次 accept 递增 nonce，
   * App 的 effect 看到新 nonce 就切小节 → 滚过去 → 短暂高亮。
   */
  const [locateSignal, setLocateSignal] = useState<{ target: LocateTarget; nonce: number } | null>(null);
  const [regrouping, setRegrouping] = useState(false);
  // 右栏切换时属性组件会卸载，未保存的分组随当前块保留。
  const [groupDraft, setGroupDraft] = useState<{ key: string; value: string } | null>(null);
  const [refreshing, setRefreshing] = useState(false);
  const [localBlocks, setLocalBlocks] = useState<Record<string, Block[]>>({});
  /** 按块身份追踪加载，拖动不会把加载状态留在原位置。 */
  const [blockLoading, setBlockLoading] = useState<Record<string, boolean>>({});
  const [localStructure, setLocalStructure] = useState<{
    chapters?: string[];
    sections?: Record<string, string[]>;
    titles?: Record<string, string>;
    added?: { chapters: NewChapter[]; sections: Record<string, NewSection[]> };
    removed?: { chapters: string[]; sections: Record<string, string[]> };
  }>({});
  // 只有结构或内容覆盖层非空才有待保存的修改，排序、删除和更新统一生效。
  const dirty = Object.keys(localStructure).length > 0 || Object.keys(localBlocks).length > 0;

  const snapshotRef = useRef<DraftSnapshot>({ blocks: {}, structure: {} });
  snapshotRef.current = { blocks: localBlocks, structure: localStructure };
  const snapshot = useCallback((): DraftSnapshot => {
    // 深拷一份，否则栈里存的会是同一个对象引用，撤销时「改回旧值」等于没改
    const original = snapshotRef.current;
    const copy = JSON.parse(JSON.stringify(original)) as DraftSnapshot;
    for (const [id, blocks] of Object.entries(copy.blocks)) {
      copy.blocks[id] = blocks.map((block, i) => patchBlock(original.blocks[id][i], block));
    }
    return copy;
  }, []);

  const draftIdRef = useRef<string>(`draft-${Date.now().toString(36)}`);
  const baseRevisionRef = useRef<string>("");
  const prevProfileRef = useRef<string>(profile);
  if (prevProfileRef.current !== profile) {
    // 换档案 = 换草稿。不换的话，AI 的变更会应用到上一个档案上。
    prevProfileRef.current = profile;
    draftIdRef.current = `draft-${Date.now().toString(36)}`;
    baseRevisionRef.current = "";
  }

  const draftOps = useDraftOps(() => ({
    profileId: profile,
    draftId: draftIdRef.current,
    baseRevision: baseRevisionRef.current,
  }));

  const runStructure = useCallback(
    (
      meta: {
        kind:
          | "renameNode"
          | "addChapter"
          | "addSection"
          | "deleteChapter"
          | "deleteSection"
          | "reorder";
        targetId: string;
        summary: string;
        source?: OpSource;
      },
      nextOf: (prev: typeof localStructure) => typeof localStructure,
    ) => {
      const prevBlocks = snapshotRef.current.blocks;
      const prevStructure = snapshotRef.current.structure as typeof localStructure;
      const nextStructure = nextOf(prevStructure);
      const nextSnap = {
        blocks: prevBlocks,
        structure: nextStructure,
      } as DraftSnapshot;
      draftOps.run(
        meta,
        () => {
          setLocalStructure(nextStructure);
          return nextSnap;
        },
        snapshot,
      );
    },
    [draftOps, snapshot],
  );

  const restore = useCallback((snap: DraftSnapshot) => {
    setLocalBlocks(snap.blocks as Record<string, Block[]>);
    setLocalStructure(snap.structure as typeof localStructure);
  }, []);

  const cancelTrialRef = useRef<(() => void) | null>(null);
  const resetEditor = () => {
    cancelTrialRef.current?.();
    setLocalStructure({});
    setLocalBlocks({});
    setBlockLoading({});
    setGroupDraft(null);
    draftOps.reset();
  };

  /**
   * 渲染用的章节树：把 preview 的原始顺序与 localStructure 里的「待存顺序」
   * 合并。拖完立刻看到新顺序，不用等保存、也不用改接口返回的数据。
   */
  type Structure = typeof localStructure;
  function mergeChapters(raw: Chapter[], localStructure: Structure) {
    if (Object.keys(localStructure).length === 0) return raw;

    const titles = localStructure.titles ?? {};
    const removedCh = new Set(localStructure.removed?.chapters ?? []);
    const removedSec = localStructure.removed?.sections ?? {};
    const addedCh = localStructure.added?.chapters ?? [];
    const addedSec = localStructure.added?.sections ?? {};

    // 1) 删除
    let list = raw.filter((c) => !removedCh.has(String(c.id)));

    // 2) 新增章节（排在末尾）
    list = [
      ...list,
      ...addedCh.map((chapter) => ({ ...chapter, summary: null, guide: "", sections: [] })),
    ];

    // 3) 章节顺序
    if (localStructure.chapters?.length) {
      const byId = new Map(list.map((c) => [String(c.id), c]));
      const next = localStructure.chapters
        .map((id) => byId.get(id))
        .filter(Boolean) as typeof list;
      // 长度不一致说明数据对不上（比如刚新增/删除还没同步顺序表），保留现有顺序
      if (next.length === list.length) list = next;
    }

    // 4) 逐章处理小节：删除 → 新增 → 排序 → 改标题
    return list.map((ch) => {
      const cid = String(ch.id);
      const gone = new Set(removedSec[cid] ?? []);
      let secs = ch.sections.filter((s) => !gone.has(String(s.id)));
      const extra = (addedSec[cid] ?? []).map((section): Section => ({
        ...section,
        renderer: "table_section",
        metrics: [],
        intro: "",
        findings: null,
        blocks: [],
      }));
      secs = [...secs, ...extra];

      const wanted = localStructure.sections?.[cid];
      if (wanted?.length) {
        const byId = new Map(secs.map((s) => [String(s.id), s]));
        const next = wanted.map((id) => byId.get(id)).filter(Boolean) as typeof secs;
        if (next.length === secs.length) secs = next;
      }

      const chTitle = titles[`ch:${cid}`];
      return {
        ...ch,
        title: chTitle ?? ch.title,
        sections: secs.map((s) => {
          const t = titles[`sec:${cid}:${String(s.id)}`];
          return t == null ? s : { ...s, title: t };
        }),
      };
    });
  }

  const chapters = useMemo(
    () => mergeChapters(preview?.chapters ?? [], localStructure),
    [preview, localStructure],
  );

  const flatSections = useMemo(() => {
    const out: { chapter: string; section: Section }[] = [];
    chapters.forEach((ch) =>
      ch.sections.forEach((s) => out.push({ chapter: ch.title, section: s }))
    );
    return out;
  }, [chapters]);

  const activeSec = flatSections.find((s) => s.section.id === activeSection);

  const previewRef = useRef(preview);
  previewRef.current = preview;
  const proposalSeq = useRef(0);

  const blocksOf = useCallback(
    (section: Section): Block[] => localBlocks[section.id] ?? section.blocks,
    [localBlocks]
  );

  const currentBlock: Block | null = useMemo(() => {
    if (!selected || !activeSec) return null;
    const list = blocksOf(activeSec.section);
    return list[selected.idx] ?? null;
  }, [selected, activeSec, blocksOf]);

  const fetchMetricData = async (metricName: string): Promise<BlockData | null> => {
    if (!profile || !metricName) return null;
    const draftId = draftIdRef.current;
    const isCurrent = () => profile === currentProfile.current && draftId === draftIdRef.current;
    try {
      let def = metricDefs[metricName];
      if (!def) {
        const full = await fetchProfile(profile);
        if (!isCurrent()) return null;
        const rawMetrics = (full.parts as any)?.metrics?.metrics;
        if (!Array.isArray(rawMetrics)) return null;
        def = rawMetrics.find((m) => String(m.id) === metricName);
      }
      if (!def?.module) return null;
      const res = await previewMetric(profile, def);
      if (!isCurrent()) return null;
      if (res.requiresLLM) {
        message.info(`「${metricName}」需要调用大模型，可手动试跑`);
        return null;
      }
      const data = trialData(res);
      if (!data) message.warning(res.mock
        ? "取数失败，仅返回示例数据，未回填画布"
        : "没有可回填的数据，在「更多」中点击「重新取数」查看完整分析");
      return data;
    } catch (e: any) {
      if (isCurrent()) message.warning(`「${metricName}」取数失败：${e.message}`);
      return null;
    }
  };

  const pendingLoads = useRef(new Map<string, Block>());
  const loadBlock = async (sid: string, target: Block, hasFieldMap = false) => {
    const key = blockId(target);
    pendingLoads.current.set(key, target);
    setBlockLoading((prev) => ({ ...prev, [key]: true }));
    try {
      const data = await fetchMetricData(target.metric);
      if (!data || pendingLoads.current.get(key) !== target) return;
      // 保留取数期间的样式修改，已有手动试跑或刷新结果时不再覆盖。
      const matches = (b: Block) => blockId(b) === key && b.metric === target.metric && !b.data;
      setLocalBlocks((prev) => {
        const blocks = prev[sid];
        if (!blocks?.some(matches)) return prev;
        return { ...prev, [sid]: blocks.map((b) => matches(b) ? fillBlock(b, data) : b) };
      });
      if (hasFieldMap && snapshotRef.current.blocks[sid]?.some(matches)) {
        message.warning(`已换成「${target.metric}」，字段映射仍沿用旧指标，可在右侧重新选字段`);
      }
    } finally {
      if (pendingLoads.current.get(key) === target) {
        pendingLoads.current.delete(key);
        setBlockLoading((prev) => {
          const next = { ...prev };
          delete next[key];
          return next;
        });
      }
    }
  };

  const updateBlock = (patch: Record<string, unknown>) => {
    if (!selected || !activeSec || !currentBlock) return;
    const sec = activeSec.section;
    const idx = selected.idx;
    const list = [...blocksOf(sec)];
    const cur = list[idx];

    const { metric: nextMetric, ...rest } = patch as {
      metric?: unknown;
      [k: string]: unknown;
    };

    const metricChanged =
      typeof nextMetric === "string" && nextMetric !== (cur.metric ?? "");

    list[idx] = patchBlock(cur, {
      ...(typeof nextMetric === "string" ? { metric: nextMetric } : {}),
      ...(metricChanged ? { data: null, sample: false } : {}),
      config: { ...(cur.config as any), ...rest },
    });
    if (metricChanged || !sameDraft(cur.config, list[idx].config)) cancelTrialRef.current?.();
    const nextBlocks = { ...snapshotRef.current.blocks, [sec.id]: list };
    draftOps.run(
      {
        kind: "updateBlock",
        targetId: blockId(cur),
        summary: `修改「${cur.metric || "内容块"}」`,
      },
      () => {
        setLocalBlocks((prev) => ({ ...prev, [sec.id]: list }));
        return { blocks: nextBlocks as Record<string, Block[]>, structure: snapshotRef.current.structure };
      },
      snapshot,
    );

    if (metricChanged && nextMetric) {
      const cfg = cur.config ?? {};
      void loadBlock(sec.id, list[idx], Boolean(cfg.items || cfg.rows || cfg.label || cfg.value));
    }
  };

  const changeBlockShape = (index: number, shape: ChartShape | "table") => {
    if (!activeSec) return;
    const sec = activeSec.section;
    const list = [...blocksOf(sec)];
    const block = list[index];
    if (!block) return;
    if (shape !== "table") {
      const candidate = {
        ...block,
        config: {
          ...(block.config as any),
          chart_type: shape === "barh" ? "bar" : shape,
          chart_options: {
            ...((block.config as any).chart_options ?? {}),
            vertical: shape === "barh",
          },
        },
      } as Block;
      const state = chartAvailability(candidate)[shape];
      if (!state.enabled) {
        const label = chartShapes.find((item) => item.value === shape)?.label ?? shape;
        message.warning(`当前数据不能切换为${label}：${state.reason}`);
        return;
      }
    }
    let patch: Record<string, unknown>;
    if (block.type === "chart" && shape === "table") {
      patch = chartToTablePatch(block);
    } else if (block.type === "table" && shape !== "table") {
      patch = tableToChartPatch(block, shape);
    } else if (block.type === "chart") {
      patch = {
        config: {
          ...(block.config as any),
          chart_type: shape === "barh" ? "bar" : shape,
          chart_options: {
            ...((block.config as any).chart_options ?? {}),
            vertical: shape === "barh",
          },
        },
      };
    } else {
      return;
    }
    const { type: nextType, config: nextConfig, ...rest } = patch as any;
    list[index] = patchBlock(block, {
      ...(nextType ? { type: String(nextType) } : {}),
      ...(nextConfig ? { config: nextConfig } : {}),
      ...rest,
    });
    const nextBlocks = { ...snapshotRef.current.blocks, [sec.id]: list };
    draftOps.run(
      { kind: "updateBlock", targetId: blockId(block), summary: `切换为${shape === "table" ? "表格" : shape}` },
      () => {
        setLocalBlocks((prev) => ({ ...prev, [sec.id]: list }));
        return { blocks: nextBlocks as Record<string, Block[]>, structure: snapshotRef.current.structure };
      },
      snapshot,
    );
    selectBlock(sec.id, index);
  };

  const groupBlocks = (from: number, to: number, edge: "left" | "right") => {
    if (!activeSec || from === to) return;
    const sec = activeSec.section;
    const list = [...blocksOf(sec)];
    if (!list[from] || !list[to] || list[from].type === "row" || list[to].type === "row") return;
    const dragged = list[from];
    const target = list[to];
    const first = edge === "left" ? dragged : target;
    const second = edge === "left" ? target : dragged;
    const row: Block = {
      type: "row",
      metric: "",
      config: {
        ratios: [1, 1],
        blocks: [savedBlockShape(first), savedBlockShape(second)],
      },
      data: {
        children: [
          { data: first.data ?? null },
          { data: second.data ?? null },
        ],
      },
    };
    const next = [...list];
    const at = Math.min(from, to);
    for (const index of [from, to].sort((a, b) => b - a)) next.splice(index, 1);
    next.splice(at, 0, row);
    const nextBlocks = { ...snapshotRef.current.blocks, [sec.id]: next };
    draftOps.run(
      {
        kind: "updateBlock",
        targetId: blockId(row),
        summary: `把「${first.metric || first.type}」和「${second.metric || second.type}」并排`,
      },
      () => {
        setLocalBlocks((prev) => ({ ...prev, [sec.id]: next }));
        return { blocks: nextBlocks as Record<string, Block[]>, structure: snapshotRef.current.structure };
      },
      snapshot,
    );
    selectBlock(sec.id, at);
  };

  const setRowRatios = (index: number, ratios: number[]) => {
    if (!activeSec) return;
    const sec = activeSec.section;
    const list = [...blocksOf(sec)];
    const row = list[index];
    if (!row || row.type !== "row") return;
    list[index] = patchBlock(row, { config: { ...(row.config as any), ratios: ratios.map((v) => Math.max(0.1, v)) } });
    const nextBlocks = { ...snapshotRef.current.blocks, [sec.id]: list };
    draftOps.run(
      { kind: "updateBlock", targetId: blockId(row), summary: "调整并排块宽度" },
      () => {
        setLocalBlocks((prev) => ({ ...prev, [sec.id]: list }));
        return { blocks: nextBlocks as Record<string, Block[]>, structure: snapshotRef.current.structure };
      },
      snapshot,
    );
  };

  const replaceRowChildren = (index: number, children: Block[], ratios?: number[]) => {
    if (!activeSec) return;
    const sec = activeSec.section;
    const list = [...blocksOf(sec)];
    const row = list[index];
    if (!row || row.type !== "row") return;
    if (!children.length) list.splice(index, 1);
    else if (children.length === 1) list[index] = children[0];
    else {
      list[index] = patchBlock(row, {
        config: {
          ...(row.config as any),
          ratios: ratios ?? (row.config as any)?.ratios ?? children.map(() => 1),
          blocks: children.map(savedBlockShape),
        },
        data: { children: children.map((child) => ({ data: child.data ?? null })) },
      });
    }
    const nextBlocks = { ...snapshotRef.current.blocks, [sec.id]: list };
    draftOps.run(
      { kind: "updateBlock", targetId: blockId(row), summary: children.length > 1 ? "调整并排组" : "拆开并排组" },
      () => {
        setLocalBlocks((prev) => ({ ...prev, [sec.id]: list }));
        return { blocks: nextBlocks as Record<string, Block[]>, structure: snapshotRef.current.structure };
      },
      snapshot,
    );
    selectBlock(sec.id, Math.min(index, list.length - 1));
  };

  const rowChildrenOf = (row: Block): Block[] => {
    const raw = Array.isArray((row.config as any)?.blocks) ? (row.config as any).blocks as any[] : [];
    const payloads = Array.isArray((row.data as any)?.children) ? (row.data as any).children as any[] : [];
    return raw.map((child, index) => restoredChild(child, payloads[index]));
  };

  const removeRowChild = (index: number, childIndex: number) => {
    if (!activeSec) return;
    const row = blocksOf(activeSec.section)[index];
    if (!row || row.type !== "row") return;
    const children = rowChildrenOf(row);
    if (!children[childIndex]) return;
    children.splice(childIndex, 1);
    replaceRowChildren(index, children);
  };

  const ungroupRow = (index: number) => {
    if (!activeSec) return;
    const sec = activeSec.section;
    const list = [...blocksOf(sec)];
    const row = list[index];
    if (!row || row.type !== "row") return;
    const children = rowChildrenOf(row);
    list.splice(index, 1, ...children);
    const nextBlocks = { ...snapshotRef.current.blocks, [sec.id]: list };
    draftOps.run(
      { kind: "updateBlock", targetId: blockId(row), summary: "拆分并排块" },
      () => {
        setLocalBlocks((prev) => ({ ...prev, [sec.id]: list }));
        return { blocks: nextBlocks as Record<string, Block[]>, structure: snapshotRef.current.structure };
      },
      snapshot,
    );
    selectBlock(sec.id, index);
  };

  const confirmDelete = (what: string, detail: string, onOk: () => void) => {
    Modal.confirm({
      title: `删除${what}？`,
      content: detail,
      okText: "删除",
      okButtonProps: { danger: true },
      cancelText: "取消",
      onOk,
    });
  };

  /* 删除类提案要危险分级（issue #535）：改标题和删章删节不能共用一个「接受」，
   * 手抖点错不该丢一整章。接受前弹强确认，列出影响面；非删除类照旧一键接受。 */
  const confirmDestructive = (items: PendingChange[], onOk: () => void) => {
    const dels = items.filter(
      (it) => it.kind === "deleteChapter" || it.kind === "deleteSection" || it.kind === "removeBlock",
    );
    if (!dels.length) {
      onOk();
      return;
    }
    Modal.confirm({
      title: dels.length === 1 ? "确认这项删除？" : `确认删除这 ${dels.length} 项？`,
      content: (
        <div>
          <ul style={{ paddingLeft: 18, margin: "4px 0" }}>
            {dels.map((it) => (
              <li key={it.id}>{it.summary}</li>
            ))}
          </ul>
          <p style={{ margin: 0, opacity: 0.75 }}>删除后可用「撤销本轮」整体退回。</p>
        </div>
      ),
      okText: "删除",
      okButtonProps: { danger: true },
      cancelText: "取消",
      onOk,
    });
  };

  const deleteBlock = (index = selected?.idx) => {
    if (index === undefined || !activeSec) return;
    const { section } = activeSec;
    const target = blocksOf(section)[index];
    if (!target) return;
    const label = target.metric || target.type;
    const targetId = blockId(target);
    const draftId = draftIdRef.current;
    const metricId = String(target.metric ?? "").trim();
    const others: string[] = [];
    if (metricId) {
      for (const { section: sec } of flatSections) {
        for (const block of blocksOf(sec)) {
          if (blockId(block) === targetId) continue;
          if (String(block.metric ?? "").trim() !== metricId) continue;
          const secTitle = localStructure.titles?.[sec.id] ?? sec.title ?? sec.id;
          if (!others.includes(secTitle)) others.push(secTitle);
        }
      }
    }
    const impact = metricId
      ? others.length
        ? `指标「${metricId}」还在 ${others.length} 个地方用着：${others.slice(0, 3).join("、")}${others.length > 3 ? "…" : ""}。删掉这一块不影响那些。`
        : `指标「${metricId}」只被这一块使用，删掉后报告里就没有它了。`
      : "";
    confirmDelete(
      "块",
      `将删除「${section.title}」的第 ${index + 1} 块「${label}」。${impact ? ` ${impact}` : ""}保存前可以撤销。`,
      () => {
        if (profile !== currentProfile.current || draftId !== draftIdRef.current) return;
        const { blocks, structure } = snapshotRef.current;
        const list = blocks[section.id] ?? section.blocks;
        const position = list.findIndex((block) => blockId(block) === targetId);
        if (position < 0) return;
        const next = { ...blocks, [section.id]: list.filter((_, i) => i !== position) };
        draftOps.run(
          { kind: "removeBlock", targetId, summary: `删除「${label}」` },
          () => {
            setLocalBlocks(next);
            return { blocks: next, structure };
          },
          snapshot,
        );
      dispatch({ type: "removeBlock", id: section.id, index: position });
    });
  };

  const duplicateBlock = (index = selected?.idx) => {
    if (index === undefined || !activeSec) return;
    const { section } = activeSec;
    const list = [...blocksOf(section)];
    const source = list[index];
    if (!source) return;

    let config: Record<string, unknown>;
    try {
      config = structuredClone(source.config ?? {});
    } catch {
      // 老浏览器兜底：config 里不会有函数/循环引用，浅拷贝胜过直接失败
      config = { ...(source.config ?? {}) };
    }

    const copy: Block = {
      type: source.type,
      metric: source.metric,
      config,
      data: null,
    };

    list.splice(index + 1, 0, copy);
    const nextBlocksDup = { ...snapshotRef.current.blocks, [section.id]: list };
    draftOps.run(
      {
        kind: "duplicateBlock",
        targetId: blockId(source),
        summary: `复制「${source.metric || "内容块"}」`,
      },
      () => {
        setLocalBlocks((prev) => ({ ...prev, [section.id]: list }));
        return {
          blocks: nextBlocksDup as Record<string, Block[]>,
          structure: snapshotRef.current.structure,
        };
      },
      snapshot,
    );
    dispatch({ type: "insertBlock", id: section.id, index: index + 1 });
    selectBlock(section.id, index + 1);
  };

  const forgetSections = (ids: string[]) => {
    const fallback = flatSections.find(({ section }) => !ids.includes(section.id));
    dispatch({ type: "removeSections", ids, fallback: fallback?.section.id ?? "" });
  };

  /* ---------- 结构编辑 ---------- */

  /** 改标题：只记覆盖，不动 preview */
  const renameNode = (key: string, title: string, source: OpSource = "manual") => {
    runStructure(
      { kind: "renameNode", targetId: key, summary: `改标题为「${title}」`, source },
      (prev) => ({ ...prev, titles: { ...(prev.titles ?? {}), [key]: title } }),
    );
  };

  /**
   * 生成不冲突的 id。
   * 章节/小节的 id 会作为 report.yaml 的键和 content_templates.sections 的键，
   * 撞了就会覆盖别人的配置，所以必须查一遍现有的。
   */
  const freshId = (prefix: string, taken: Set<string>) => {
    let n = 1;
    while (taken.has(`${prefix}_${n}`)) n += 1;
    return `${prefix}_${n}`;
  };

  // 同轮前几项可能还没渲染，按传入的累计草稿重新合并预览。
  const proposalView = (draft: DraftSnapshot) => {
    const st = draft.structure as Structure;
    const raw = previewRef.current?.chapters ?? [];
    const tree = mergeChapters(raw, st);
    const chapter = (cid: string) => tree.find((c) => String(c.id) === cid);
    const section = (cid: string, sid: string) => chapter(cid)?.sections.find((s) => String(s.id) === sid);
    const blocksOf = (s: Section) => draft.blocks[s.id] ?? s.blocks;
    const sectionOrder = (cid: string): string[] => {
      const explicit = st.sections?.[cid];
      if (Array.isArray(explicit) && explicit.length) return explicit.map(String);
      return (chapter(cid)?.sections ?? []).map((s) => String(s.id));
    };
    const occupied = (id: string) =>
      raw.some((c) => String(c.id) === id || c.sections.some((s) => String(s.id) === id)) ||
      st.added?.chapters.some((c) => c.id === id) ||
      Object.values(st.added?.sections ?? {}).some((list) => list.some((s) => s.id === id)) ||
      st.removed?.chapters.includes(id) ||
      Object.values(st.removed?.sections ?? {}).some((ids) => ids.includes(id)) ||
      Object.prototype.hasOwnProperty.call(draft.blocks, id);
    return { st, tree, chapter, section, blocksOf, sectionOrder, occupied };
  };

  type ProposalView = ReturnType<typeof proposalView>;
  const applyProposal = (update: (view: ProposalView, draft: DraftSnapshot) => DraftSnapshot) =>
    (snap: () => DraftSnapshot) => {
      const draft = snap();
      return update(proposalView(draft), draft);
    };

  // 与手动新增的 chapter_N、<章>_sec_N 分开编号。
  const proposalId = (view: ProposalView, kind: "chapter" | "section") => {
    const pending = draftOps.getPending();
    let id: string;
    do {
      id = `ai_${kind}_${++proposalSeq.current}`;
    } while (view.occupied(id) || pending.some((p) => p.targetId === id || p.targetId.endsWith(`:${id}`)));
    return id;
  };

  const proposeRename = (key: string, title: string, summary?: string): string | undefined => {
    const [kind, cid, ...rest] = key.split(":");
    const isSection = kind === "sec" && rest.length > 0;
    const chapterId = isSection || kind === "ch" ? cid : key;
    const sectionId = rest.join(":");
    const target = (view: ProposalView) => isSection
      ? view.section(chapterId, sectionId)
      : view.chapter(chapterId);
    // 使用发出请求时的标题，避免将模型回复期间的手改误算成提案的原值。
    const original = target(proposalView({ blocks: localBlocks, structure: localStructure }))?.title;
    const label = original || (isSection ? `小节 ${chapterId}/${sectionId}` : `章节 ${chapterId}`);
    const targetId = isSection ? key : `ch:${chapterId}`;
    draftOps.propose({
      kind: "renameNode",
      targetId,
      summary: summary || `把「${label}」改成「${title}」`,
      before: original == null ? `（${label} 已不在草稿里）` : original.trim() || "（空标题）",
      after: title,
      apply: applyProposal((view, draft) => {
        const live = target(view);
        if (!live || original == null) throw new Error("找不到要改名的章节或小节");
        if (live.title === title) return draft;
        if (live.title !== original) throw new Error("标题已变更，请重新确认");
        const titles = { ...view.st.titles, [targetId]: title };
        return { ...draft, structure: { ...view.st, titles } };
      }),
    });
    return undefined;
  };

  const duplicateAddition = (view: ProposalView, title: string, parent?: string) => {
    const sameTitle = (value?: string | null) => value?.trim() === title.trim();
    const nodes = parent ? view.chapter(parent)?.sections : view.tree;
    if (nodes?.some(node => sameTitle(node.title))) return `草稿中已有「${title}」，已跳过重复新增。`;
    if (draftOps.getPending().some(p => sameTitle(p.after) && (parent
      ? p.kind === "addSection" && p.targetId.startsWith(parent + ":")
      : p.kind === "addChapter"))) return `「${title}」已有待审提案，请先处理。`;
  };

  const proposeAddChapter = (title: string, summary?: string, resuming = false): string | undefined => {
    const view = proposalView(snapshotRef.current);
    const duplicate = resuming && duplicateAddition(view, title);
    if (duplicate) return duplicate;
    const id = proposalId(view, "chapter");
    draftOps.propose({
      kind: "addChapter",
      targetId: id,
      summary: summary || `新增章节「${title}」`,
      before: "（不存在）",
      after: title,
      apply: applyProposal(({ st, tree, occupied }, draft) => {
        if (occupied(id)) throw new Error("章节编号已被占用");
        if (resuming && tree.some(c => c.title?.trim() === title.trim())) {
          throw new Error("已存在同名章节，请核对后拒绝这项重复提案");
        }
        const chapter = { id, number: tree.length + 1, title, sections: [] };
        const added = st.added ?? { chapters: [], sections: {} };
        const structure = {
          ...st,
          chapters: st.chapters && [...st.chapters, id],
          added: { ...added, chapters: [...added.chapters, chapter] },
        };
        return { ...draft, structure };
      }),
    });
    return undefined;
  };

  const proposeAddSection = (chapterId: string, title: string, summary?: string, resuming = false): string | undefined => {
    const view = proposalView(snapshotRef.current);
    const duplicate = resuming && duplicateAddition(view, title, chapterId);
    if (duplicate) return duplicate;
    const chapterTitle = view.chapter(chapterId)?.title || chapterId;
    const id = proposalId(view, "section");
    draftOps.propose({
      kind: "addSection",
      targetId: `${chapterId}:${id}`,
      summary: summary || `在「${chapterTitle}」下新增小节「${title}」`,
      before: "（不存在）",
      after: title,
      apply: applyProposal(({ st, chapter, occupied }, draft) => {
        if (!chapter(chapterId)) throw new Error("要添加小节的章节已不存在");
        if (occupied(id)) throw new Error("小节编号已被占用");
        if (resuming && chapter(chapterId)?.sections.some(s => s.title?.trim() === title.trim())) {
          throw new Error("本章已存在同名小节，请核对后拒绝这项重复提案");
        }
        const order = st.sections?.[chapterId];
        const sections = st.added?.sections ?? {};
        const structure = {
          ...st,
          sections: order ? { ...st.sections, [chapterId]: [...order, id] } : st.sections,
          added: {
            chapters: st.added?.chapters ?? [],
            sections: { ...sections, [chapterId]: [...(sections[chapterId] ?? []), { id, title }] },
          },
        };
        return { ...draft, structure };
      }),
    });
    return undefined;
  };

  const proposeDelete = (cid: string, sid?: string) => {
    const impact = (view: ProposalView) => {
      const chapter = view.chapter(cid);
      const section = sid == null ? undefined : view.section(cid, sid);
      if (!chapter || (sid != null && !section)) return;
      const sections = (section ? [section] : chapter.sections).map((s) => ({
        id: s.id, title: s.title, blocks: view.blocksOf(s).map(savedBlockShape),
      }));
      const count = section ? view.blocksOf(section).length : sections.length;
      return { title: (section ?? chapter).title, sections, count };
    };
    const original = impact(proposalView({ blocks: localBlocks, structure: localStructure }));
    if (!original) return "删除目标不存在（章节或小节 id 找不到），未提交";
    const { count, title } = original;
    const whole = sid == null;
    const name = whole ? "章节" : "小节";
    const detail = whole ? `${count} 个小节` : `${count} 个内容块`;
    draftOps.propose({
      kind: whole ? "deleteChapter" : "deleteSection",
      targetId: whole ? cid : `${cid}:${sid}`,
      summary: `删除${name}「${title}」${count ? `及其下 ${detail}` : ""}`,
      before: `${title}（${count} ${whole ? "节" : "块"}）`,
      after: "（移除）",
      apply: applyProposal((view, draft) => {
        const live = impact(view);
        if (!live) throw new Error(`要删除的${name}已不存在`);
        if (!sameDraft(original, live)) throw new Error(`${name}内容已变更，请重新确认删除范围`);
        const { st } = view;
        const next = { ...st };
        const blocks = { ...draft.blocks };
        const titles = { ...st.titles };
        for (const s of live.sections) {
          delete blocks[s.id];
          delete titles[`sec:${cid}:${s.id}`];
        }
        const removed = st.removed ?? { chapters: [], sections: {} };
        if (sid == null) {
          delete titles[`ch:${cid}`];
          next.chapters = st.chapters?.filter((id) => id !== cid);
          if (st.sections) {
            next.sections = { ...st.sections };
            delete next.sections[cid];
          }
          if (st.added) {
            next.added = {
              chapters: st.added.chapters.filter((c) => c.id !== cid),
              sections: { ...st.added.sections },
            };
            delete next.added.sections[cid];
          }
          if (!st.added?.chapters.some((c) => c.id === cid)) {
            next.removed = { ...removed, chapters: [...removed.chapters, cid] };
          }
        } else {
          const order = st.sections?.[cid];
          if (order) next.sections = { ...st.sections, [cid]: order.filter((id) => id !== sid) };
          const added = st.added?.sections[cid];
          if (st.added && added?.some((s) => s.id === sid)) {
            const sections = { ...st.added.sections, [cid]: added.filter((s) => s.id !== sid) };
            next.added = { ...st.added, sections };
          } else {
            const sections = { ...removed.sections, [cid]: [...(removed.sections[cid] ?? []), sid] };
            next.removed = { ...removed, sections };
          }
        }
        if (st.titles) next.titles = titles;
        return { blocks, structure: next };
      }),
    });
  };

  const proposeDeleteChapter = (chapterId: string) => proposeDelete(chapterId);
  const proposeDeleteSection = (chapterId: string, sectionId: string) => proposeDelete(chapterId, sectionId);

  const proposeAddBlock = (
    sectionId: string,
    metric: string,
    opts?: { type?: string; title?: string; summary?: string; position?: number },
  ) => {
    const view = proposalView(snapshotRef.current);
    const parent = view.tree.find((c) => c.sections.some((s) => String(s.id) === sectionId));
    if (!parent) return "添加块找不到目标小节（该 id 不在任何章节下），未提交";
    const chapterId = String(parent.id);
    const section = view.section(chapterId, sectionId);
    if (!section) return "添加块找不到目标小节，未提交";
    const type = opts?.type || "chart";
    const title = opts?.title;
    const label = title || metric || type;
    /* 插入位置（issue #531）：1=最前，省略或超出末尾=追加。 */
    const place = (len: number) => {
      if (opts?.position == null || !Number.isFinite(opts.position)) return len;
      return Math.max(0, Math.min(len, Math.trunc(opts.position) - 1));
    };
    const at = place(view.blocksOf(section).length);
    const where = opts?.position == null ? "" : `（第 ${at + 1} 位）`;
    draftOps.propose({
      kind: "addBlock",
      targetId: sectionId,
      summary: opts?.summary || `在「${section.title || sectionId}」下新增 ${type} 块「${label}」${where}`,
      before: `（该节现有 ${view.blocksOf(section).length} 块）`,
      after: `${type} · ${label}${where}`,
      apply: applyProposal((current, draft) => {
        const live = current.section(chapterId, sectionId);
        if (!live) throw new Error("要添加内容块的小节已不存在");
        const block: Block = { type, metric, data: null, config: title ? { title } : {} };
        const list = [...current.blocksOf(live)];
        list.splice(place(list.length), 0, block);
        const blocks = { ...draft.blocks, [sectionId]: list };
        return { ...draft, blocks };
      }),
    });
  };

  const proposeMoveSection = (
    chapterId: string,
    sectionId: string,
    position: number,
    summary?: string,
  ) => {
    const view = proposalView(snapshotRef.current);
    const chapter = view.tree.find((c) => String(c.id) === chapterId);
    if (!chapter) return "移动小节找不到目标章节，未提交";
    const order = view.sectionOrder(chapterId);
    const from = order.indexOf(sectionId);
    if (from < 0) return "移动小节找不到目标小节，未提交";
    const to = Math.max(0, Math.min(order.length - 1, Math.trunc(position) - 1));
    if (to === from) return `小节已经在第 ${to + 1} 位，无需移动`;
    const title = view.section(chapterId, sectionId)?.title || sectionId;
    draftOps.propose({
      kind: "reorder",
      targetId: `sections:${chapterId}`,
      summary: summary || `把「${title}」移到第 ${to + 1} 个`,
      before: order.map((id) => view.section(chapterId, id)?.title || id).join(" → "),
      after: (() => {
        const next = [...order];
        const [moved] = next.splice(from, 1);
        next.splice(to, 0, moved);
        return next.map((id) => view.section(chapterId, id)?.title || id).join(" → ");
      })(),
      apply: applyProposal((current, draft) => {
        const live = current.sectionOrder(chapterId);
        const at = live.indexOf(sectionId);
        if (at < 0) throw new Error("要移动的小节已不存在");
        const next = [...live];
        const [moved] = next.splice(at, 1);
        next.splice(Math.max(0, Math.min(live.length - 1, to)), 0, moved);
        // 小节顺序存在 `structure.sections[chapterId]`，不在 DraftSnapshot 顶层
        const st = draft.structure as Structure;
        return {
          ...draft,
          structure: { ...st, sections: { ...(st.sections || {}), [chapterId]: next } },
        };
      }),
    });
  };

  const proposeMoveBlock = (
    sectionId: string,
    blockIndex: number,
    position: number,
    summary?: string,
  ) => {
    const view = proposalView(snapshotRef.current);
    const parent = view.tree.find((c) => c.sections.some((s) => String(s.id) === sectionId));
    if (!parent) return "移动块找不到目标小节（该 id 不在任何章节下），未提交";
    const chapterId = String(parent.id);
    const section = view.section(chapterId, sectionId);
    if (!section) return "移动块找不到目标小节，未提交";
    const list = view.blocksOf(section);
    const from = Math.trunc(blockIndex) - 1;
    if (from < 0 || from >= list.length) {
      return `移动块的序号 ${blockIndex} 越界（该节共 ${list.length} 块），未提交`;
    }
    const to = Math.max(0, Math.min(list.length - 1, Math.trunc(position) - 1));
    if (to === from) return `块已经在第 ${to + 1} 位，无需移动`;
    const label = (b: Block) => String((b.config as any)?.title || b.metric || b.type || "内容块");
    draftOps.propose({
      kind: "moveBlock",
      targetId: `${sectionId}:${from}`,
      summary: summary || `把「${label(list[from])}」移到第 ${to + 1} 个`,
      before: list.map(label).join(" → "),
      after: (() => {
        const next = [...list];
        const [moved] = next.splice(from, 1);
        next.splice(to, 0, moved);
        return next.map(label).join(" → ");
      })(),
      apply: applyProposal((current, draft) => {
        const live = current.section(chapterId, sectionId);
        if (!live) throw new Error("要移动的块所在小节已不存在");
        const cur = [...current.blocksOf(live)];
        if (from >= cur.length) throw new Error("块序号已越界（列表变短了）");
        if (blockId(cur[from]) !== blockId(list[from])) throw new Error("目标块已变化，请拒绝此提案并重新引用");
        const [moved] = cur.splice(from, 1);
        cur.splice(Math.max(0, Math.min(cur.length, to)), 0, moved);
        return { ...draft, blocks: { ...draft.blocks, [sectionId]: cur } };
      }),
    });
  };

  const proposeDuplicateBlock = (
    sectionId: string,
    blockIndex: number,
    summary?: string,
  ) => {
    const view = proposalView(snapshotRef.current);
    const parent = view.tree.find((c) => c.sections.some((s) => String(s.id) === sectionId));
    if (!parent) return "复制块找不到目标小节（该 id 不在任何章节下），未提交";
    const chapterId = String(parent.id);
    const section = view.section(chapterId, sectionId);
    if (!section) return "复制块找不到目标小节，未提交";
    const list = view.blocksOf(section);
    const at = Math.trunc(blockIndex) - 1;
    if (at < 0 || at >= list.length) {
      return `复制块的序号 ${blockIndex} 越界（该节共 ${list.length} 块），未提交`;
    }
    const source = list[at];
    const label = String((source.config as any)?.title || source.metric || source.type || "内容块");
    draftOps.propose({
      kind: "duplicateBlock",
      targetId: `${sectionId}:${at}`,
      summary: summary || `复制「${label}」`,
      before: `该节 ${list.length} 块`,
      after: `该节 ${list.length + 1} 块（副本紧随其后）`,
      apply: applyProposal((current, draft) => {
        const live = current.section(chapterId, sectionId);
        if (!live) throw new Error("要复制的内容块所在小节已不存在");
        const cur = [...current.blocksOf(live)];
        if (at >= cur.length) throw new Error("块序号已越界（列表变短了）");
        if (blockId(cur[at]) !== blockId(source)) throw new Error("目标块已变化，请拒绝此提案并重新引用");
        const src = cur[at];
        let config: Record<string, unknown>;
        try {
          config = structuredClone(src.config ?? {});
        } catch {
          config = { ...(src.config ?? {}) };
        }
        const copy: Block = { ...src, config, data: null };
        cur.splice(at + 1, 0, copy);
        return { ...draft, blocks: { ...draft.blocks, [sectionId]: cur } };
      }),
    });
  };

  const proposeUpdateBlock = (
    sectionId: string,
    blockIndex: number,
    patch: Record<string, unknown>,
    summary?: string,
  ) => {
    const view = proposalView(snapshotRef.current);
    const parent = view.tree.find((c) => c.sections.some((s) => String(s.id) === sectionId));
    if (!parent) return "修改块找不到目标小节（该 id 不在任何章节下），未提交";
    const chapterId = String(parent.id);
    const section = view.section(chapterId, sectionId);
    if (!section) return "修改块找不到目标小节，未提交";
    const list = view.blocksOf(section);
    const at = Math.trunc(blockIndex) - 1;
    if (at < 0 || at >= list.length) {
      return `修改块的序号 ${blockIndex} 越界（该节共 ${list.length} 块），未提交`;
    }

    const cur = list[at];
    const label = String((cur.config as any)?.title || cur.metric || cur.type || "内容块");

    /*
     * `metric` 是块的**顶层字段**，不是 config 里的键（属性栏那条路径
     * 也专门拆过这一处）。混进 config 会让渲染和取数读不到。
     */
    const { metric: nextMetric, ...configPatch } = patch as {
      metric?: unknown;
      [k: string]: unknown;
    };
    const metricChanged =
      typeof nextMetric === "string" && nextMetric !== (cur.metric ?? "");

    const valueOf = (block: Block, key: string) => key === "metric"
      ? block.metric : (block.config as Record<string, unknown> | undefined)?.[key];
    const fields = Object.entries(patch).map(([key, to]) => ({ key, from: valueOf(cur, key), to }));

    draftOps.propose({
      kind: "updateBlock",
      targetId: `${sectionId}:${at}`,
      summary: (summary || `「${section.title}」第 ${blockIndex} 块「${label}」`) +
        (metricChanged ? "（换指标后需重新取数）" : ""),
      fields,
      apply: applyProposal((current, draft) => {
        const live = current.section(chapterId, sectionId);
        if (!live) throw new Error("要改的块所在小节已不存在");
        const blocks = [...current.blocksOf(live)];
        if (at >= blocks.length) throw new Error("块序号已越界（列表变短了）");
        if (blockId(blocks[at]) !== blockId(cur)) throw new Error("目标块已变化，请拒绝此提案并重新引用");
        const target = blocks[at];
        blocks[at] = patchBlock(target, {
          ...(typeof nextMetric === "string" ? { metric: nextMetric } : {}),
          // 换指标必须丢旧数据，理由见上面的注释
          ...(metricChanged ? { data: null, sample: false } : {}),
          ...(Object.keys(configPatch).length
            ? { config: { ...(target.config as object), ...configPatch } }
            : {}),
        } as Partial<Block>);
        return { ...draft, blocks: { ...draft.blocks, [sectionId]: blocks } };
      }),
    });
  };

  const deleteChapterNow = (chapterId: string) => {
    const title = chapters.find((ch) => ch.id === chapterId)?.title || chapterId;
    forgetSections(chapters.find((ch) => ch.id === chapterId)?.sections.map((s) => s.id) ?? []);
    runStructure(
      { kind: "deleteChapter", targetId: chapterId, summary: `删除章节「${title}」` },
      (prev) => ({
        ...prev,
        removed: {
          chapters: [...(prev.removed?.chapters ?? []), chapterId],
          sections: prev.removed?.sections ?? {},
        },
        // 顺序表里也要剔掉，否则保存时长度校验会不通过
        chapters: prev.chapters?.filter((id) => id !== chapterId),
        // 同 deleteSection：本次新加的章要从 added 里摘掉，不能只记 removed
        added: prev.added
          ? {
              ...prev.added,
              chapters: prev.added.chapters.filter(
                (c: any) => String(c.id) !== chapterId
              ),
            }
          : prev.added,
      }),
    );
  };

  const deleteChapter = (chapterId: string) => {
    const title = chapters.find((c) => c.id === chapterId)?.title || chapterId;
    confirmDelete(
      "章节",
      `「${title}」及其下所有小节都会从报告里移除。保存前还能靠刷新页面找回。`,
      () => deleteChapterNow(chapterId)
    );
  };

  const deleteSectionNow = (chapterId: string, sectionId: string) => {
    const secTitle =
      chapters.find((c) => c.id === chapterId)?.sections.find((s) => s.id === sectionId)?.title ||
      sectionId;
    forgetSections([sectionId]);
    runStructure(
      { kind: "deleteSection", targetId: `${chapterId}:${sectionId}`, summary: `删除小节「${secTitle}」` },
      (prev) => ({
      ...prev,
      removed: {
        chapters: prev.removed?.chapters ?? [],
        sections: {
          ...(prev.removed?.sections ?? {}),
          [chapterId]: [
            ...(prev.removed?.sections?.[chapterId] ?? []),
            sectionId,
          ],
        },
      },
      /*
       * 如果这个节是本次新加的，直接从 added 里摘掉。
       * 只记进 removed 不够 —— 渲染是「先删后加」，加回来就又出现了，
       * 而且保存时会把它当成新节写进 YAML，等于删了个寂寞。
       */
      added: prev.added
        ? {
            ...prev.added,
            sections: {
              ...prev.added.sections,
              [chapterId]: (prev.added.sections[chapterId] ?? []).filter(
                (s: any) => String(s.id) !== sectionId
              ),
            },
          }
        : prev.added,
      sections: prev.sections
        ? {
            ...prev.sections,
            [chapterId]: (prev.sections[chapterId] ?? []).filter(
              (id) => id !== sectionId
            ),
          }
        : prev.sections,
      }),
    );
  };

  const deleteSection = (chapterId: string, sectionId: string) => {
    const ch = chapters.find((c) => c.id === chapterId);
    const title = ch?.sections.find((s) => s.id === sectionId)?.title || sectionId;
    confirmDelete(
      "小节",
      `「${title}」及其下所有块都会从报告里移除。保存前还能靠刷新页面找回。`,
      () => deleteSectionNow(chapterId, sectionId)
    );
  };

  const addChapter = () => {
    const taken = new Set([
      ...chapters.map((chapter) => String(chapter.id)),
      ...(localStructure.removed?.chapters ?? []),
    ]);
    const id = freshId("chapter", taken);
    runStructure(
      { kind: "addChapter", targetId: id, summary: "新增章节「新章节」" },
      (prev) => ({
        ...prev,
        chapters: prev.chapters && [...prev.chapters, id],
        added: {
          chapters: [
            ...(prev.added?.chapters ?? []),
            { id, number: chapters.length + 1, title: "新章节", sections: [] },
          ],
          sections: prev.added?.sections ?? {},
        },
      }),
    );
    return id;
  };

  const addSection = (chapterId: string) => {
    const ch = chapters.find((c) => String(c.id) === chapterId);
    if (!ch) return;
    const taken = new Set([
      ...flatSections.map(({ section }) => String(section.id)),
      ...Object.values(localStructure.removed?.sections ?? {}).flat(),
    ]);
    const id = freshId(`${chapterId}_sec`, taken);
    runStructure(
      { kind: "addSection", targetId: `${chapterId}:${id}`, summary: "新增小节「新小节」" },
      (prev) => ({
      ...prev,
      sections: prev.sections?.[chapterId]
        ? { ...prev.sections, [chapterId]: [...prev.sections[chapterId], id] }
        : prev.sections,
      added: {
        chapters: prev.added?.chapters ?? [],
        sections: {
          ...(prev.added?.sections ?? {}),
          [chapterId]: [
            ...(prev.added?.sections?.[chapterId] ?? []),
            { id, title: "新小节" },
          ],
        },
      },
      }),
    );
    return id;
  };

  const addBlock = (sectionId: string, block: Block) => {
    const { metric } = block;
    const sec = flatSections.find((s) => s.section.id === sectionId)?.section;
    if (!sec) return;
    const list = [...blocksOf(sec)];
    const idx = list.length;
    list.push(block);
    const nextBlocksAdd = { ...snapshotRef.current.blocks, [sectionId]: list };
    draftOps.run(
      {
        kind: "addBlock",
        targetId: blockId(block),
        summary: `添加「${block.metric || "内容块"}」`,
      },
      () => {
        setLocalBlocks((prev) => ({ ...prev, [sectionId]: list }));
        return {
          blocks: nextBlocksAdd as Record<string, Block[]>,
          structure: snapshotRef.current.structure,
        };
      },
      snapshot,
    );
    selectBlock(sectionId, idx);

    if (metric && profile && !block.data) void loadBlock(sectionId, block);
  };

  // 只清除本次已提交的配置。异步取数更新 data 不算手工修改。
  const commitWritten = (submitted: DraftSnapshot) => {
    const shape = (blocks: Block[]) => blocks.map(savedBlockShape);
    setLocalBlocks((prev) => {
      const next = { ...prev };
      for (const [sid, blocks] of Object.entries(submitted.blocks)) {
        if (next[sid] && sameDraft(shape(next[sid]), shape(blocks))) delete next[sid];
      }
      return Object.keys(next).length === Object.keys(prev).length ? prev : next;
    });
    setLocalStructure((prev) => (sameDraft(prev, submitted.structure) ? {} : prev));
    draftOps.reset(true);
    draftIdRef.current = `draft-${Date.now().toString(36)}`;
  };

  // 原始配置保留扩展字段。只提交实际编辑过的配置分段。
  const handleSave = async (review = false): Promise<boolean> => {
    if (!profile || !dirty || loading || refreshing || saving || chatBusy || draftOps.getPending().length) return false;
    const draftId = draftIdRef.current;
    const isCurrent = () => draftIdRef.current === draftId && profile === currentProfile.current;
    const submitted = snapshot();
    const submittedStructure = submitted.structure as typeof localStructure;
    const sectionsToSave = flatSections
      .map(({ section }) => section.id)
      .filter((id) => Object.prototype.hasOwnProperty.call(submitted.blocks, id));
    const hasStructure = Object.keys(submittedStructure).length > 0;
    if (sectionsToSave.length === 0 && !hasStructure) return false;
    setSaving(true);
    // 写盘成功之后才置 true：catch 里靠它区分「没写进去」和「写进去了没读回来」
    let written = false;
    try {
      const full = await fetchProfile(profile);
      if (!isCurrent()) return false;
      const parts = full.parts as Record<string, any>;
      const changes: Record<string, unknown> = {};

      // block 配置的落点是 render.content_templates.sections
      const render = (parts.render ??= {});
      const templates = (render.content_templates ??= {});
      const templateSections = (templates.sections ??= {});

      for (const sid of sectionsToSave) {
        const clean = (submitted.blocks[sid] ?? []).map(savedBlockShape);
        const existing = templateSections[sid] ?? {};
        templateSections[sid] = { ...existing, blocks: clean };
      }

      /*
       * 结构的落点：report.yaml 的 chapters[]。
       * 顺序、标题、增删都在这里一次性写回。
       */
      if (sectionsToSave.length) changes.render = render;
      if (hasStructure) {
        const report = parts.report;
        if (!report || (report.chapters != null && !Array.isArray(report.chapters))) {
          throw new Error("报告章节配置无效");
        }
        const titles = submittedStructure.titles ?? {};
        const removedCh = new Set(submittedStructure.removed?.chapters ?? []);
        const removedSec = submittedStructure.removed?.sections ?? {};
        const addedCh = submittedStructure.added?.chapters ?? [];
        const addedSec = submittedStructure.added?.sections ?? {};

        // 1) 删除章节
        let reportChapters: any[] = (report.chapters ?? []).filter(
          (c: any) => !removedCh.has(String(c.id))
        );

        // 2) 新增章节
        if (addedCh.length) reportChapters = [...reportChapters, ...structuredClone(addedCh)];

        // 3) 章节顺序
        if (submittedStructure.chapters?.length) {
          const byId = new Map(reportChapters.map((c) => [String(c.id), c]));
          const reordered = submittedStructure.chapters
            .map((id) => byId.get(id))
            .filter(Boolean);
          // 防御：万一有 id 对不上（配置被外部改过），保留原数组不写坏
          if (reordered.length === reportChapters.length) {
            reportChapters = reordered;
          }
        }

        // 4) 逐章：删小节 → 加小节 → 排小节 → 改标题
        for (const chapter of reportChapters) {
          const cid = String(chapter.id);
          if (!Array.isArray(chapter.sections)) chapter.sections = [];

          const gone = new Set(removedSec[cid] ?? []);
          if (gone.size) {
            chapter.sections = chapter.sections.filter(
              (s: any) => !gone.has(String(s.id))
            );
          }
          const extra = addedSec[cid];
          if (extra?.length) {
            chapter.sections = [...chapter.sections, ...extra.map((s) => ({ ...s, renderer: "table_section", metrics: [] }))];
          }

          const wanted = submittedStructure.sections?.[cid];
          if (wanted?.length) {
            const byId = new Map(
              chapter.sections.map((s: any) => [String(s.id), s])
            );
            const reordered = wanted.map((id) => byId.get(id)).filter(Boolean);
            if (reordered.length === chapter.sections.length) {
              chapter.sections = reordered;
            }
          }

          const ct = titles[`ch:${cid}`];
          if (ct != null) chapter.title = ct;
          for (const s of chapter.sections) {
            const st = titles[`sec:${cid}:${String(s.id)}`];
            if (st != null) s.title = st;
          }
        }

        report.chapters = reportChapters;
        changes.report = report;
      }

      // 分析计划读取 report 中的指标，渲染读取 render 中的块。保留已有的汇总等隐式依赖。
      for (const sid of sectionsToSave) {
        const section = parts.report?.chapters?.flatMap((chapter: Chapter) => chapter.sections ?? [])
          .find((s: Section) => String(s.id) === sid);
        if (!section) throw new Error(`小节 ${sid} 已不在报告中，请刷新后重试`);
        const previous = section.metrics ?? [];
        if (!Array.isArray(previous)) throw new Error(`小节 ${sid} 的指标列表格式无效`);
        const required = (submitted.blocks[sid] ?? []).map((b) => b.metric).filter(Boolean);
        if (required.some((id) => !previous.includes(id))) {
          section.metrics = [...new Set([...previous, ...required])];
          changes.report = parts.report;
        }
        if (!section.renderer && (submitted.blocks[sid] ?? []).length) {
          section.renderer = "table_section";
          changes.report = parts.report;
        }
      }

      const removals = submittedStructure.removed;
      const destructive = !!removals && (removals.chapters.length || Object.values(removals.sections).some(ids => ids.length));
      if (review || destructive || draftOps.receipts.some(r => r.source === "ai" && r.status === "已应用")) {
        const saved = await confirmAction({
          kind: "body", profile, revision: full.revision,
          parts: changes as Record<string, Record<string, unknown>>,
        }, () => isCurrent() && sameDraft(submitted, snapshot()));
        if (!saved) return false;
      } else {
        await saveProfile(profile, changes);
      }
      written = true;
      if (!isCurrent()) return false;
      invalidateRealPreview();
      const fresh = await fetchPreview(profile, false, false, mockPreview);
      if (!isCurrent()) return false;
      setPreview(fresh);
      rememberRealPreview(fresh);
      commitWritten(submitted);
      message.success(`已保存「${fresh.title || profile}」的正文`);
      const sections = fresh.chapters.flatMap((c) => c.sections);
      if (!sections.some((s) => s.id === activeSection)) {
        dispatch({ type: "section", id: sections[0]?.id ?? "" });
      }
      return true;
    } catch (e: any) {
      if (!isCurrent()) return false;
      if (written) {
        commitWritten(submitted);
        message.warning(`已保存，但画布没能重新读取：${e.message}。在「更多」中点「重新取数」重试`);
      } else {
        message.error(`保存失败：${e.message}`);
      }
      return false;
    } finally {
      setSaving(false);
    }
  };

  /** 拖拽排序：把 from 位置的 block 放到 to 位置 */
  const moveBlockTo = (from: number, to: number) => {
    if (!activeSec || from === to) return;
    const list = [...blocksOf(activeSec.section)];
    if (from < 0 || to < 0 || from >= list.length || to >= list.length) return;
    const [moved] = list.splice(from, 1);
    list.splice(to, 0, moved);
    const secId = activeSec.section.id;
    const nextBlocksMove = { ...snapshotRef.current.blocks, [secId]: list };
    draftOps.run(
      {
        kind: "moveBlock",
        targetId: blockId(moved),
        summary: `移动「${moved.metric || "内容块"}」`,
      },
      () => {
        setLocalBlocks((prev) => ({ ...prev, [secId]: list }));
        return {
          blocks: nextBlocksMove as Record<string, Block[]>,
          structure: snapshotRef.current.structure,
        };
      },
      snapshot,
    );
    selectBlock(secId, to);
  };

  const groupMetric = currentBlock && metricDefs[currentBlock.metric];
  const groupKey = JSON.stringify([profile, activeSection, currentBlock && blockId(currentBlock), currentBlock?.metric, groupMetric?.field]);
  const groupDisabled = dirty || saving || running || loading || refreshing || trialBusy || regrouping || chatBusy || Object.values(blockLoading).some(Boolean);
  const handleGroupSave = async (field: string) => {
    if (profile !== currentProfile.current || groupDisabled || !currentBlock || typeof groupMetric?.field !== "string") return;
    setRegrouping(true);
    try {
      await saveGroupField(profile, currentBlock.metric, groupMetric.field, field);
      if (profile !== currentProfile.current) return;
      setGroupDraft(null);
      resetRunState();
      setPreview(null);
      setLocalBlocks({});
      clearMetrics();
      message.success("共享指标分组已保存");
      invalidateRealPreview();
      const [full, fresh] = await Promise.all([fetchProfile(profile), fetchPreview(profile, false, false, mockPreview)]);
      if (profile !== currentProfile.current) return;
      applyProfileMetrics(full);
      setPreview(fresh);
      rememberRealPreview(fresh);
      if (!fresh.chapters.some((chapter) => chapter.sections.some((section) => section.id === activeSection))) {
        dispatch({ type: "profile", first: fresh.chapters.flatMap((c) => c.sections)[0]?.id ?? "" });
      }
    } catch (e) {
      message.error(e instanceof Error ? e.message : "分组保存失败");
    } finally {
      setRegrouping(false);
    }
  };

  // 试跑会重新读取指标定义。初次异步载入目录不代表用户换了指标。
  const trialTarget = JSON.stringify([
    profile, conversation, draftIdRef.current, activeSection, currentBlock && blockId(currentBlock),
    currentBlock?.type, currentBlock?.metric, currentBlock?.config, currentBlock?.metric && metricDefs[currentBlock.metric],
    groupDraft?.key === groupKey ? groupDraft.value : null,
  ]);
  const [trialRef, setTrialRef] = useState<{ id: string; target: string; metric: string } | null>(null);
  const targetRef = useRef(trialTarget);
  useLayoutEffect(() => {
    targetRef.current = trialTarget;
    setTrialRef(null);
    return () => cancelTrialRef.current?.();
  }, [trialTarget]);

  const handlePreviewMetric = async () => {
    if (!profile || profile !== currentProfile.current || !currentBlock || !activeSec
      || targetRef.current !== trialTarget || cancelTrialRef.current || regrouping || refreshing) return;
    const metricName = currentBlock.metric;
    if (!metricName) {
      message.info("这个块没有绑定指标");
      return;
    }
    const draftId = draftIdRef.current;
    let hide: (() => void) | undefined;
    let dismiss: (() => void) | undefined;
    const finish = () => {
      if (cancelTrialRef.current !== finish) return;
      cancelTrialRef.current = null;
      hide?.();
      dismiss?.();
      setTrialBusy(false);
    };
    const isCurrent = () => cancelTrialRef.current === finish
      && profile === currentProfile.current && draftId === draftIdRef.current
      && targetRef.current === trialTarget;
    setTrialRef(null);
    cancelTrialRef.current = finish;
    setTrialBusy(true);
    try {
      hide = message.loading("试跑中…", 0);
      const full = await fetchProfile(profile);
      if (!isCurrent()) return;
      const rawMetrics = (full.parts as any)?.metrics?.metrics;
      const list: any[] = Array.isArray(rawMetrics) ? rawMetrics : [];
      const def = list.find((m) => String(m.id) === metricName);
      if (!def || !def.module) {
        message.warning(!def ? `档案里找不到指标 ${metricName}` : `指标 ${metricName} 未配置模块`);
        return;
      }
      const draftField = groupDraft?.key === groupKey && source.groupFields.includes(groupDraft.value)
        ? groupDraft.value : undefined;
      const trial = def.module === "terms_distribution" && draftField ? { ...def, field: draftField } : def;
      let res = await previewMetric(profile, trial, false, undefined, conversation);
      if (!isCurrent()) return;
      hide();
      hide = undefined;
      if (res.requiresLLM) {
        const content = <LLMPreviewScope scope={res.scope} reason={res.reason} />;
        if (res.scope?.complete === false) {
          Modal.warning({ title: `「${metricName}」无法试跑`, width: 560, content, okText: "关闭" });
          return;
        }
        const ok = await new Promise<boolean>((resolve) => {
          const dialog = Modal.confirm({
            title: `「${metricName}」需要调用大模型`,
            width: 560,
            content,
            okText: "确认试跑",
            cancelText: "取消",
            onOk: () => resolve(isCurrent()),
            onCancel: () => resolve(false),
            afterClose: () => resolve(false),
          });
          dismiss = () => {
            resolve(false);
            dialog.destroy();
          };
        });
        dismiss = undefined;
        if (!isCurrent() || !ok) return;
        hide = message.loading("调用模型中…", 0);
        const revision = res.scope?.revision;
        if (typeof revision !== "string" || !revision) {
          message.error("缺少试跑范围版本，请确认前后端已同步更新");
          return;
        }
        res = await previewMetric(profile, trial, true, revision);
        if (!isCurrent()) return;
        if (res.requiresLLM) {
          message.error(res.reason || "模型试跑未执行，检查模型配置后再试");
          return;
        }
      }

      const payload = trialData(res);
      if (payload) {
        if (res.trialId) setTrialRef({ id: res.trialId, target: trialTarget, metric: metricName });
        const sid = activeSec.section.id;
        const key = blockId(currentBlock);
        const update = (blocks: Block[]) => blocks.map((b) =>
          blockId(b) === key && b.metric === metricName && sameDraft(b.config, currentBlock.config)
            ? fillBlock(b, payload) : b
        );
        // 只更新已有覆盖层，避免试跑产生待保存的修改。
        setLocalBlocks((prev) => prev[sid] ? { ...prev, [sid]: update(prev[sid]) } : prev);
        setPreview((prev) => prev && ({ ...prev, chapters: prev.chapters.map((chapter) => ({
          ...chapter, sections: chapter.sections.map((s) =>
            s.id === sid ? { ...s, blocks: update(s.blocks) } : s),
        })) }));
      }
      const degraded = res.data && typeof res.data === "object" && "_error" in res.data
        ? String(res.data._error || "模型未返回完整结果") : null;
      Modal.info({
        title: res.mock ? "示例数据 · 未回填画布" : `试跑结果 · ${metricName}`,
        width: 760,
        content: <>
          {res.mock && <p>真实取数失败，以下示例仅供查看格式。{res.error}</p>}
          {degraded && <p>模型试跑已降级，未回填画布。{degraded}</p>}
          {!res.mock && !payload && !degraded && <p>没有可回填的数据，在「更多」中点击「重新取数」查看完整分析。</p>}
          {res.trialId && payload && <p>切到对话后可勾选本次试跑摘要。仅分享统计范围和总数，分组指标还可包含组数与首项，不附明细。</p>}
          <TrialResultView data={res.data ?? {}} />
        </>,
      });
    } catch (e: any) {
      if (isCurrent()) message.error(`试跑失败：${humanError(e)}`);
    } finally {
      finish();
    }
  };

  const handleRefreshPreview = async (force = false): Promise<boolean> => {
    if (!profile || profile !== currentProfile.current || loading || saving || refreshing || regrouping || trialBusy) return false;
    setTrialRef(null);
    setRefreshing(true);
    try {
      let fresh: ReportPreview;
      if (force) {
        const result = await refreshRealPreview(true);
        if (!result.ok || !result.preview) return false;
        fresh = result.preview;
      } else {
        invalidateRealPreview();
        fresh = await fetchPreview(profile, false, false, mockPreview);
        setPreview(fresh);
        rememberRealPreview(fresh);
      }
      if (profile !== currentProfile.current) return false;
      if (force && fresh.mock === false) {
        const results = new Map<string, BlockData>();
        for (const chapter of fresh.chapters) {
          for (const section of chapter.sections) {
            for (const block of section.blocks) {
              if (block.metric && block.sample !== true && realData(block.data)) {
                results.set(block.metric, block.data);
              }
            }
          }
        }
        setLocalBlocks((drafts) => Object.fromEntries(Object.entries(drafts).map(([id, blocks]) =>
          [id, blocks.map((block) => {
            const data = results.get(block.metric);
            return data ? fillBlock(block, data) : block;
          })])));
      }
      if (!dirty && !fresh.chapters.some((c) => c.sections.some((s) => s.id === activeSection))) {
        dispatch({ type: "profile", first: fresh.chapters.flatMap((c) => c.sections)[0]?.id ?? "" });
      }
      return true;
    } catch (e: any) {
      if (force) return false;
      message.error(`报告配置读取失败：${e.message}`);
      return false;
    } finally {
      setRefreshing(false);
    }
  };

  /**
   * 章节重排。
   * 只记顺序，真正写回在保存时做 —— 和 block 改动同一套「攒着一起存」。
   */
  const reorderChapters = (orderedIds: string[]) => {
    runStructure(
      { kind: "reorder", targetId: "chapters", summary: "调整章节顺序" },
      (prev) => ({ ...prev, chapters: orderedIds }),
    );
  };

  /** 某章内的小节重排 */
  const reorderSections = (chapterId: string, orderedIds: string[]) => {
    runStructure(
      { kind: "reorder", targetId: `sections:${chapterId}`, summary: "调整小节顺序" },
      (prev) => ({
        ...prev,
        sections: { ...(prev.sections || {}), [chapterId]: orderedIds },
      }),
    );
  };


  const review = (action: () => DraftSnapshot | null): boolean => {
    if (saving || loading || profile !== currentProfile.current) return false;
    try {
      const result = action();
      if (result) {
        snapshotRef.current = result;
        restore(result);
        return true;
      }
      return false;
    } catch (error) {
      message.warning(error instanceof Error ? error.message : "操作未应用，请检查当前草稿");
      return false;
    }
  };

  /**
   * 接受一批 AI 改动，成功就把用户带到改动处（issue #9）。
   *
   * items 必须在 accept 之前取好 —— accept 会把它们从待审队列里摘掉，
   * 之后再去查就查不到了。
   */
  const acceptWithLocate = (items: PendingChange[], action: () => DraftSnapshot | null) => {
    if (!review(action)) return;
    const target = locateOf(items);
    if (target) setLocateSignal({ target, nonce: Date.now() });
  };

  return { chapters, flatSections, activeSec, blocksOf, currentBlock, dirty, saving, refreshing, trialBusy,
    changeCount: draftOps.changeCount,
    regrouping, groupDraft, setGroupDraft, groupMetric, groupKey, groupDisabled, blockLoading, resetEditor,
    addChapter, addSection, addBlock, renameNode, deleteChapter, deleteSection, deleteBlock, duplicateBlock, updateBlock,
    changeBlockShape, groupBlocks, setRowRatios, removeRowChild, ungroupRow,
    reorderChapters, reorderSections, moveBlockTo, handleSave, handleRefreshPreview, handleGroupSave, handlePreviewMetric,
    undo: () => { if (saving) return; const s = draftOps.undo(); if (s) restore(s); },
    redo: () => { if (saving) return; const s = draftOps.redo(); if (s) restore(s); },
    canUndo: draftOps.canUndo && !saving,
    canRedo: draftOps.canRedo && !saving,
    nextUndo: draftOps.nextUndo,
    nextRedo: draftOps.nextRedo,
    draftContext: draftOps.context,
    proposeRename,
    proposeAddChapter,
    proposeAddSection,
    proposeDeleteChapter,
    proposeDeleteSection,
    proposeAddBlock,
    proposeMoveSection,
    proposeMoveBlock,
    proposeDuplicateBlock,
    proposeUpdateBlock,
    receipts: draftOps.receipts, getPending: draftOps.getPending,
    currentTrial: trialRef?.target === trialTarget ? trialRef : null,
    undoableIds: saving || loading ? [] : draftOps.undoableIds,
    undoAccepted: (id: string) => review(() => draftOps.undoAccepted(id)),
    pendingChanges: draftOps.pending,
    pendingTurns: draftOps.pendingTurns,
    acceptChange: (id: string) =>
      confirmDestructive(
        draftOps.pending.filter((it) => it.id === id),
        () => acceptWithLocate(
          draftOps.getPending().filter((it) => it.id === id),
          () => draftOps.accept(id, snapshot),
        ),
      ),
    rejectChange: draftOps.reject,
    acceptTurn: (turnNo: number) =>
      confirmDestructive(
        draftOps.pending.filter((it) => it.turn === turnNo),
        () => acceptWithLocate(
          draftOps.getPending().filter((it) => it.turn === turnNo),
          () => draftOps.acceptTurn(turnNo, snapshot),
        ),
      ),
    locateSignal,
    rejectTurn: draftOps.rejectTurn,
    undoRound: (turnNo: number) => review(() => draftOps.undoRound(turnNo)),
    nextTurn: draftOps.nextTurn };
}
