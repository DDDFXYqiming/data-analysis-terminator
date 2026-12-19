import { useEffect, useReducer, useRef, useState, type SetStateAction } from "react";
import { message } from "antd";
import { ApiError, cancelPreview, fetchEditorContext, fetchOpeningPreview, fetchPreview, fetchPreviewProgress, fetchProfiles, humanError, isBackendStartupError, readWhenBackendReady, type PreviewProgress, type ProfileDetail } from "./api";
import type { ProfileMeta, ReportPreview } from "./types";
import type { FieldDef } from "./components/FieldsTab";
import { keepBlockIds } from "./selection";
import type { useEditorSelection } from "./useEditorSelection";
import { forgetRealPreview, loadRealPreviews, realPreviewFetchedAt, storeRealPreview } from "./previewStorage";
import type { PreviewMode } from "./previewStatus";

type ProfileData = Pick<ProfileDetail, "parts" | "fields" | "groupFields" | "dataset">;

export type PoolField = { name: string; type: string; alias?: string };
export type PreviewRefreshResult = {
  ok: boolean;
  kind: "real" | "fallback" | "busy" | "error";
  preview?: ReportPreview;
  error?: string;
  lastSuccessAt?: string;
};

function poolFields(full: ProfileData | null): PoolField[] {
  const data = full?.parts.data as { required_fields?: unknown; field_types?: unknown } | null | undefined;
  const names = Array.isArray(data?.required_fields) ? data.required_fields : [];
  const types = (data?.field_types && typeof data.field_types === "object" ? data.field_types : {}) as Record<string, unknown>;
  const aliases = new Map(full?.fields?.map(f => [f.name, f.alias]));
  return names
    .filter((name): name is string => typeof name === "string" && !!name.trim())
    .map((name) => ({ name, alias: aliases.get(name), type: typeof types[name] === "string" ? String(types[name]) : "string" }));
}

type Metrics = {
  dataset?: ProfileData["dataset"];
  sourceReadOnly?: boolean;
  fields: FieldDef[];
  groupFields: string[];
  poolFields: PoolField[];
  profileMetrics: { id: string; module?: string; title?: string; field?: string }[];
  metricDefs: Record<string, Record<string, unknown>>;
};
const emptyMetrics: Metrics = { dataset: undefined, sourceReadOnly: false, fields: [], groupFields: [], poolFields: [], profileMetrics: [], metricDefs: {} };
type State = Metrics & { profile: string; preview: ReportPreview | null; loading: boolean; fieldsStatus: "loading" | "ready" | "error"; loadError: string | null; backendWaiting: boolean; backendUnavailable: boolean };
type Action =
  | { type: "switch"; name: string }
  | { type: "metrics"; full: ProfileData | null }
  | { type: "preview"; value: SetStateAction<State["preview"]> }
  | { type: "loading" }
  | { type: "loaded" }
  | { type: "loadError"; message: string | null; unavailable?: boolean }
  | { type: "backendWaiting"; waiting: boolean }
  | { type: "fieldsLoading" }
  | { type: "fieldsError" }
  | { type: "fields"; fields: FieldDef[] };

function initial(profile: string): State {
  return { profile, loading: !!profile, fieldsStatus: "loading", preview: null, loadError: null, backendWaiting: false, backendUnavailable: false, ...emptyMetrics };
}

function reduce(state: State, action: Action): State {
  switch (action.type) {
    case "switch": return state.profile === action.name ? state : initial(action.name);
    case "loading": return { ...state, loading: true, loadError: null, backendWaiting: false, backendUnavailable: false };
    case "preview": {
      const preview = typeof action.value === "function" ? action.value(state.preview) : action.value;
      const incoming = preview?.dataset;
      const current = state.dataset;
      const dataset = incoming && (!current || incoming.datasetId !== current.datasetId || incoming.version >= current.version)
        ? incoming : current;
      return { ...state, preview, dataset };
    }
    case "loaded": return { ...state, loading: false };
    case "loadError": return { ...state, loadError: action.message, backendUnavailable: !!action.unavailable };
    case "backendWaiting": return { ...state, backendWaiting: action.waiting };
    // 保存字段后局部更新，避免整页重取把用户正在编辑的其他草稿冲掉
    case "fieldsLoading": return { ...state, fieldsStatus: "loading" };
    case "fieldsError": return { ...state, fieldsStatus: "error" };
    case "fields": return { ...state, fields: action.fields, fieldsStatus: "ready" };
    case "metrics": {
      if (!action.full) return { ...state, ...emptyMetrics };
      const part = action.full.parts.metrics as { metrics?: Record<string, unknown>[] } | undefined;
      const list = Array.isArray(part?.metrics) ? part.metrics.filter((m) => m?.id) : [];
      return {
        ...state, fieldsStatus: "ready", dataset: action.full.dataset ?? state.dataset, groupFields: action.full.groupFields ?? [],
        sourceReadOnly: action.full.parts.data?.connected_read_only === true,
        fields: action.full.fields ?? [],
        poolFields: poolFields(action.full),
        profileMetrics: list.map((m) => ({
          id: String(m.id),
          module: typeof m.module === "string" ? m.module : undefined,
          title: typeof m.title === "string" ? m.title : undefined,
          field: typeof m.field === "string" ? m.field : undefined,
        })),
        metricDefs: Object.fromEntries(list.map((m) => [String(m.id), m])),
      };
    }
  }
}

export function useProfile(select: ReturnType<typeof useEditorSelection>["dispatch"]) {
  const [state, dispatch] = useReducer(reduce, undefined, () => initial(new URLSearchParams(location.search).get("profile") ?? ""));
  const { profile } = state;
  const currentProfile = useRef(profile);
  currentProfile.current = profile;
  const [listStatus, setListStatus] = useState<"loading" | "ready" | "error">("loading");
  const [listAttempt, setListAttempt] = useState(0);
  const [profiles, setProfiles] = useState<ProfileMeta[]>([]);
  const [contextAttempt, setContextAttempt] = useState(0);
  const contextVersion = useRef(0);
  const { loading, loadError } = state;

  useEffect(() => {
    if (!profile || loading || loadError) return;
    let cancelled = false;
    const version = ++contextVersion.current;
    fetchEditorContext(profile).then((full) => {
      if (!cancelled && contextVersion.current === version) dispatch({ type: "metrics", full });
    }).catch(() => {
      if (!cancelled && contextVersion.current === version) dispatch({ type: "fieldsError" });
    });
    return () => { cancelled = true; };
  }, [profile, loading, loadError, contextAttempt]);

  useEffect(() => {
    const controller = new AbortController();
    setListStatus("loading");
    readWhenBackendReady(fetchProfiles, controller.signal).then(({ profiles }) => {
      if (controller.signal.aborted) return;
      setProfiles(profiles);
      setListStatus("ready");
    }).catch(() => {
      if (controller.signal.aborted) return;
      setListStatus("error");
      if (currentProfile.current) message.error("无法获取方案列表，请检查后端服务");
    });
    return () => controller.abort();
  }, [listAttempt]);

  const [reloadTick, setReloadTick] = useState(0);
  const [mockPreview, setMockPreviewState] = useState<boolean>(() => {
    try { return localStorage.getItem("dat.mockPreview") === "1"; } catch { return false; }
  });
  const [realPreviews] = useState(loadRealPreviews);
  const previewRequest = useRef(0);
  // Even on a same-range requery, an ES index may have gained rows without
  // changing the configured period. Notify other views when they must re-read.
  const [ledgerDataVersion, setLedgerDataVersion] = useState(0);
  const sharedPreviewRetry = useRef<string | null>(null);
  const [previewMode, setPreviewMode] = useState<PreviewMode>("structure");
  const [previewError, setPreviewError] = useState<string | null>(null);
  const [previewStale, setPreviewStale] = useState(false);
  const [lastReceipt, setLastReceipt] = useState<{profile: string; fetchedAt: string | null} | null>(null);
  const lastRealSuccessAt = lastReceipt?.profile === profile ? lastReceipt.fetchedAt : null;
  const rememberReceipt = (data?: ReportPreview | null) =>
    setLastReceipt(data ? { profile, fetchedAt: realPreviewFetchedAt(profile, data) } : null);
  const [previewProgress, setPreviewProgress] = useState<PreviewProgress | null>(null);
  const activePreviewPoll = useRef<AbortController | null>(null);
  useEffect(() => {
    if (!profile) return;
    try {
      const key = sessionStorage.getItem("dat.preview." + profile);
      if (!key || !/^[0-9a-f]{32}$/.test(key)) return;
      sessionStorage.removeItem("dat.preview." + profile);
      void cancelPreview(profile, key, "reports").catch(() => {});
    } catch {}
  }, [profile]);
  useEffect(() => () => activePreviewPoll.current?.abort(), [profile]);
  const [refreshFeedback, setRefreshFeedback] = useState<"idle" | "updated" | "busy">("idle");
  useEffect(() => {
    if (refreshFeedback === "idle") return;
    const timer = refreshFeedback === "updated"
      ? window.setTimeout(() => setRefreshFeedback("idle"), 2400)
      : window.setTimeout(() => setRefreshFeedback("idle"), 6500);
    return () => window.clearTimeout(timer);
  }, [refreshFeedback]);
  useEffect(() => { setRefreshFeedback("idle"); }, [profile, reloadTick]);
  const setMockPreview = (on: boolean) => {
    if (on === mockPreview) return;
    setRefreshFeedback("idle");
    setMockPreviewState(on);
    try { localStorage.setItem("dat.mockPreview", on ? "1" : "0"); } catch {  }
  };

  useEffect(() => {
    if (!profile) return;
    const controller = new AbortController();
    const requestId = ++previewRequest.current;
    const current = () => !controller.signal.aborted && requestId === previewRequest.current;
    dispatch({ type: "backendWaiting", waiting: false });
    const openFirstSection = (preview: ReportPreview) => {
      if (state.preview) return;
      select({ type: "profile", first: preview.chapters.flatMap(c => c.sections)[0]?.id ?? "" });
    };
    const cached = realPreviews.get(profile);
    rememberReceipt(cached?.data);
    setPreviewStale(cached?.stale ?? false);
    setPreviewError(null);
    const load = async () => {
      const data = await readWhenBackendReady(() => fetchOpeningPreview(profile, mockPreview), controller.signal, () => {
        if (current()) dispatch({ type: "backendWaiting", waiting: true });
      });
      if (!current()) return;
      // Only the server can verify the persisted result against the current source
      // and analysis inputs; a browser session copy cannot prove an ES revision.
      const restore = !mockPreview && !data.mock && data.previewReused && data.profile === profile;
      if (restore) {
        storeRealPreview(realPreviews, profile, { data, stale: false });
        rememberReceipt(data);
      } else if (!mockPreview) {
        forgetRealPreview(realPreviews, profile);
        rememberReceipt();
      }
      setPreviewStale(false);
      keepBlockIds(state.preview, data);
      dispatch({ type: "loadError", message: null });
      dispatch({ type: "preview", value: data });
      const builtIn = data.mock && data.mock_reason === "方案自带的虚构数据，不读取外部数据源";
      setPreviewMode(mockPreview || builtIn ? "mock" : restore ? "real" : data.mock ? "fallback" : "structure");
      setPreviewError(!mockPreview && !builtIn && data.mock ? data.mock_reason || "真实取数未成功，当前显示示例" : null);
      openFirstSection(data);
    };
    void load().catch(e => {
      if (current()) dispatch({ type: "loadError", message: humanError(e), unavailable: isBackendStartupError(e) });
    }).finally(() => {
      if (!current()) return;
      dispatch({ type: "backendWaiting", waiting: false });
      dispatch({ type: "loaded" });
    });
    return () => controller.abort();
  }, [profile, select, reloadTick, mockPreview]);

  const refreshRealPreview = async (force = true, reuseOnly = false): Promise<PreviewRefreshResult> => {
    if (!profile) return { ok: false, kind: "error", error: "尚未选择方案" };
    setLedgerDataVersion(version => version + 1);
    const requestId = ++previewRequest.current;
    const poll = new AbortController();
    activePreviewPoll.current?.abort();
    activePreviewPoll.current = poll;
    const previewKey = Array.from(crypto.getRandomValues(new Uint8Array(16)), n => n.toString(16).padStart(2, "0")).join("");
    const leave = () => {
      try { sessionStorage.setItem("dat.preview." + profile, previewKey); } catch {}
      stop();
    };
    const stop = () => {
      void cancelPreview(profile, previewKey, "reports").catch(() => message.warning("已停止等待，未确认后台是否停止"));
    };
    if (!reuseOnly) {
      window.addEventListener("pagehide", leave);
      poll.signal.addEventListener("abort", stop, {once:true});
    }
    const isCurrent = () => !poll.signal.aborted && profile === currentProfile.current && requestId === previewRequest.current;
    setPreviewProgress(null);
    let progressTimer = reuseOnly ? undefined : window.setTimeout(tick, 500);
    async function tick() {
      if (!isCurrent()) return;
      try {
        const next = await fetchPreviewProgress(profile, previewKey, poll.signal);
        if (isCurrent()) setPreviewProgress(next);
      } catch {
        // Status is optional; the preview request itself is authoritative.
      }
      if (isCurrent()) progressTimer = window.setTimeout(tick, 2000);
    }
    setRefreshFeedback("idle");
    setPreviewError(null);
    try {
      // A retry after a competing request may use the result just completed by that request.
      const fresh = await (reuseOnly ? fetchPreview(profile, false, true, false, true)
        : sharedPreviewRetry.current === profile
        ? fetchPreview(profile, false, false, false, false, previewKey, poll.signal)
        : fetchPreview(profile, force, false, false, false, previewKey, poll.signal));
      if (!isCurrent()) {
        return { ok: false, kind: "error", error: "预览请求已过期" };
      }
      if (reuseOnly && !fresh.previewReused) {
        const error = "没有可复用的结果。若上次取数仍在进行，请稍后再试。";
        message.info(error);
        return { ok: false, kind: "error", error };
      }
      sharedPreviewRetry.current = null;
      if (!fresh.mock) {
        keepBlockIds(state.preview, fresh);
        const lastSuccessAt = realPreviewFetchedAt(profile, fresh) ?? undefined;
        storeRealPreview(realPreviews, profile, { data: fresh, stale: false });
        dispatch({ type: "loadError", message: null });
        dispatch({ type: "preview", value: fresh });
        setPreviewMode("real");
        setPreviewError(null);
        setPreviewStale(false);
        rememberReceipt(fresh);
        if (reuseOnly || fresh.previewReused) message.success("已载入同条件的缓存结果，未重新计算指标。源数据有更新时请重新取数。");
        else setRefreshFeedback("updated");
        setMockPreviewState(false);
        try { localStorage.setItem("dat.mockPreview", "0"); } catch {  }
        return { ok: true, kind: "real", preview: fresh, lastSuccessAt };
      }
      const error = fresh.mock_reason || "真实取数失败，当前显示示例数据";
      const cached = realPreviews.get(profile);
      if (cached) {
        dispatch({ type: "loadError", message: null });
        if (!mockPreview) dispatch({ type: "preview", value: cached.data });
        setPreviewMode(mockPreview ? "mock" : "real");
        setPreviewError(error);
        setPreviewStale(cached.stale);
        rememberReceipt(cached.data);
        return { ok: false, kind: "fallback", preview: cached.data, error, lastSuccessAt: realPreviewFetchedAt(profile, cached.data) ?? undefined };
      }
      if (mockPreview) {
        setPreviewMode("mock");
        setPreviewError(error);
        return { ok: false, kind: "fallback", preview: fresh, error };
      }
      dispatch({ type: "loadError", message: null });
      dispatch({ type: "preview", value: fresh });
      setPreviewMode("fallback");
      setPreviewError(error);
      return { ok: false, kind: "fallback", preview: fresh, error };
    } catch (e) {
      if (!reuseOnly && !poll.signal.aborted && e instanceof TypeError) leave();
      if (poll.signal.aborted) return {ok:false, kind:"error", error:"已停止取数"};
      const error = e instanceof Error ? e.message : String(e);
      if (profile === currentProfile.current && requestId === previewRequest.current) {
        if (e instanceof ApiError && e.status === 409 && /"code"\s*:\s*"preview_in_progress"/.test(error)) {
          sharedPreviewRetry.current = profile;
          setRefreshFeedback("busy");
          return { ok: false, kind: "busy" };
        }
        sharedPreviewRetry.current = null;
        const cached = realPreviews.get(profile);
        setPreviewError(error);
        if (!mockPreview && cached) {
          dispatch({ type: "loadError", message: null });
          dispatch({ type: "preview", value: cached.data });
          setPreviewMode("real");
          rememberReceipt(cached.data);
          setPreviewStale(cached.stale);
        } else {
          if (mockPreview) setPreviewMode("mock");
          setPreviewStale(cached?.stale ?? false);
        }
      }
      return { ok: false, kind: "error", error };
    } finally {
      const keep = requestId === previewRequest.current && profile === currentProfile.current;
      window.removeEventListener("pagehide", leave);
      poll.signal.removeEventListener("abort", stop);
      poll.abort();
      window.clearTimeout(progressTimer);
      if (activePreviewPoll.current === poll) activePreviewPoll.current = null;
      if (keep) setPreviewProgress(null);
    }
  };

  // A save authorizes new layout/config, not another analysis. Do not let a later
  // failed explicit refresh bring back an entire pre-save canvas from the cache.
  const refreshSavedStructure = async (): Promise<ReportPreview | null> => {
    if (!profile || profile !== currentProfile.current) return null;
    setLedgerDataVersion(version => version + 1);
    const requestId = ++previewRequest.current;
    sharedPreviewRetry.current = null;
    const previous = realPreviews.get(profile);
    if (previous) {
      forgetRealPreview(realPreviews, profile);
      rememberReceipt(previous.data);
    }
    setPreviewStale(Boolean(previous || lastReceipt?.profile === profile));
    setPreviewMode(mockPreview ? "mock" : "structure");
    setPreviewError(null);
    setRefreshFeedback("idle");
    const fresh = await fetchPreview(profile, false, true, mockPreview, Boolean(previous && !previous.stale));
    if (profile !== currentProfile.current || requestId !== previewRequest.current) return null;
    keepBlockIds(state.preview, fresh);
    if (previous && !previous.stale && fresh.previewReused && !mockPreview) {
      storeRealPreview(realPreviews, profile, { ...previous, data: fresh });
      rememberReceipt(fresh);
      setPreviewStale(false);
      setPreviewMode("real");
    }
    dispatch({ type: "loadError", message: null });
    dispatch({ type: "preview", value: fresh });
    return fresh;
  };

  const invalidateRealPreview = () => {
    setLedgerDataVersion(version => version + 1);
    const cached = realPreviews.get(profile);
    if (cached) {
      storeRealPreview(realPreviews, profile, { ...cached, stale: true });
      rememberReceipt(cached.data);
    }
    setPreviewError(null);
    setRefreshFeedback("idle");
    setPreviewMode(mockPreview ? "mock" : cached ? "real" : "structure");
    setPreviewStale(Boolean(cached));
  };

  return {
    ...state, profiles, setProfiles, currentProfile,
    listStatus, retryList: () => setListAttempt(n => n + 1),
    cancelRefresh: () => activePreviewPoll.current?.abort(),
    mockPreview, setMockPreview, previewMode, previewError, previewStale, lastRealSuccessAt, hasRealPreview: realPreviews.has(profile), refreshFeedback, previewProgress,
    refreshRealPreview, refreshSavedStructure, invalidateRealPreview, ledgerDataVersion,
    retryContext: () => { dispatch({ type: "fieldsLoading" }); setContextAttempt(n => n + 1); },
    retryLoad: () => { dispatch({ type: "loading" }); setReloadTick(tick => tick + 1); },
    setPreview: (value: SetStateAction<State["preview"]>) => dispatch({ type: "preview", value }),
    applyProfileMetrics: (full: ProfileData) => { ++contextVersion.current; dispatch({ type: "metrics", full }); },
    clearMetrics: () => { ++contextVersion.current; dispatch({ type: "metrics", full: null }); },
    applyProfileFields: (next: FieldDef[]) => { ++contextVersion.current; dispatch({ type: "fields", fields: next }); },
    switchProfile: (name: string) => {
      if (name !== profile) sharedPreviewRetry.current = null;
      select({ type: "profile", first: "" });
      dispatch({ type: "switch", name });
    },
  };
}
