import { useEffect, useReducer, useRef, useState, type SetStateAction } from "react";
import { message } from "antd";
import { fetchEditorContext, fetchOpeningPreview, fetchPreview, fetchProfiles, type ProfileDetail } from "./api";
import type { ProfileMeta, ReportPreview } from "./types";
import type { FieldDef } from "./components/FieldsTab";
import { keepBlockIds } from "./selection";
import type { useEditorSelection } from "./useEditorSelection";
import { forgetRealPreview, loadRealPreviews, storeRealPreview } from "./previewStorage";
import type { PreviewMode } from "./previewStatus";

type ProfileData = Pick<ProfileDetail, "parts" | "fields" | "groupFields" | "dataset">;

export type PoolField = { name: string; type: string; alias?: string };
export type PreviewRefreshResult = {
  ok: boolean;
  kind: "real" | "fallback" | "error";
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
  fields: FieldDef[];
  groupFields: string[];
  poolFields: PoolField[];
  profileMetrics: { id: string; module?: string; title?: string; field?: string }[];
  metricDefs: Record<string, Record<string, unknown>>;
};
const emptyMetrics: Metrics = { dataset: undefined, fields: [], groupFields: [], poolFields: [], profileMetrics: [], metricDefs: {} };
type State = Metrics & { profile: string; preview: ReportPreview | null; loading: boolean; fieldsStatus: "loading" | "ready" | "error"; loadError: string | null };
type Action =
  | { type: "switch"; name: string }
  | { type: "metrics"; full: ProfileData | null }
  | { type: "preview"; value: SetStateAction<State["preview"]> }
  | { type: "loading" }
  | { type: "loaded" }
  | { type: "loadError"; message: string | null }
  | { type: "fieldsLoading" }
  | { type: "fieldsError" }
  | { type: "fields"; fields: FieldDef[] };

function initial(profile: string): State {
  return { profile, loading: !!profile, fieldsStatus: "loading", preview: null, loadError: null, ...emptyMetrics };
}

function reduce(state: State, action: Action): State {
  switch (action.type) {
    case "switch": return state.profile === action.name ? state : initial(action.name);
    case "loading": return { ...state, loading: true, loadError: null };
    case "preview": {
      const preview = typeof action.value === "function" ? action.value(state.preview) : action.value;
      const incoming = preview?.dataset;
      const current = state.dataset;
      const dataset = incoming && (!current || incoming.datasetId !== current.datasetId || incoming.version >= current.version)
        ? incoming : current;
      return { ...state, preview, dataset };
    }
    case "loaded": return { ...state, loading: false };
    case "loadError": return { ...state, loadError: action.message };
    case "fieldsLoading": return { ...state, fieldsStatus: "loading" };
    case "fieldsError": return { ...state, fieldsStatus: "error" };
    case "fields": return { ...state, fields: action.fields, fieldsStatus: "ready" };
    case "metrics": {
      if (!action.full) return { ...state, ...emptyMetrics };
      const part = action.full.parts.metrics as { metrics?: Record<string, unknown>[] } | undefined;
      const list = Array.isArray(part?.metrics) ? part.metrics.filter((m) => m?.id) : [];
      return {
        ...state, fieldsStatus: "ready", dataset: action.full.dataset ?? state.dataset, groupFields: action.full.groupFields ?? [],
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
    let cancelled = false;
    setListStatus("loading");
    fetchProfiles().then(({ profiles }) => {
      if (cancelled) return;
      setProfiles(profiles);
      setListStatus("ready");
    }).catch(() => {
      if (cancelled) return;
      setListStatus("error");
      if (currentProfile.current) message.error("无法获取方案列表，请检查后端服务");
    });
    return () => { cancelled = true; };
  }, [listAttempt]);

  const [reloadTick, setReloadTick] = useState(0);
  const [mockPreview, setMockPreviewState] = useState<boolean>(() => {
    try { return localStorage.getItem("dat.mockPreview") === "1"; } catch { return false; }
  });
  const [realPreviews] = useState(loadRealPreviews);
  const previewRequest = useRef(0);
  const [previewMode, setPreviewMode] = useState<PreviewMode>("structure");
  const [previewError, setPreviewError] = useState<string | null>(null);
  const [previewStale, setPreviewStale] = useState(false);
  const [lastRealSuccessAt, setLastRealSuccessAt] = useState<string | null>(null);
  const [refreshFeedback, setRefreshFeedback] = useState<"idle" | "updated">("idle");
  useEffect(() => {
    if (refreshFeedback !== "updated") return;
    const timer = window.setTimeout(() => setRefreshFeedback("idle"), 2400);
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
    let cancelled = false;
    const requestId = ++previewRequest.current;
    const openFirstSection = (preview: ReportPreview) => {
      if (state.preview) return;
      select({ type: "profile", first: preview.chapters.flatMap(c => c.sections)[0]?.id ?? "" });
    };
    const cached = realPreviews.get(profile);
    setLastRealSuccessAt(cached?.lastSuccessAt ?? null);
    setPreviewStale(cached?.stale ?? false);
    setPreviewError(null);
    const load = async () => {
      const data = await fetchOpeningPreview(profile, mockPreview);
      if (cancelled || requestId !== previewRequest.current) return;
      const compatible = cached && cached.data.sourceRevision === data.sourceRevision
        && cached.data.dataset?.datasetId === data.dataset?.datasetId
        && cached.data.dataset?.version === data.dataset?.version;
      if (cached && !compatible) {
        forgetRealPreview(realPreviews, profile);
      }
      const restore = !mockPreview && compatible;
      const preview = restore ? cached.data : data;
      setPreviewStale(compatible ? cached.stale : false);
      setLastRealSuccessAt(compatible ? cached.lastSuccessAt : null);
      dispatch({ type: "loadError", message: null });
      dispatch({ type: "preview", value: preview });
      setPreviewMode(mockPreview ? "mock" : restore ? "real" : data.mock ? "fallback" : "structure");
      setPreviewError(!mockPreview && data.mock ? data.mock_reason || "真实取数未成功，当前显示示例" : null);
      openFirstSection(preview);
    };
    void load().catch(e => {
      if (!cancelled && requestId === previewRequest.current) dispatch({ type: "loadError", message: e.message });
    }).finally(() => {
      if (!cancelled && requestId === previewRequest.current) dispatch({ type: "loaded" });
    });
    return () => { cancelled = true; };
  }, [profile, select, reloadTick, mockPreview]);

  const refreshRealPreview = async (force = true): Promise<PreviewRefreshResult> => {
    if (!profile) return { ok: false, kind: "error", error: "尚未选择方案" };
    const requestId = ++previewRequest.current;
    setRefreshFeedback("idle");
    setPreviewError(null);
    try {
      const fresh = await fetchPreview(profile, force, false, false);
      if (profile !== currentProfile.current || requestId !== previewRequest.current) {
        return { ok: false, kind: "error", error: "预览请求已过期" };
      }
      if (!fresh.mock) {
        keepBlockIds(state.preview, fresh);
        const lastSuccessAt = new Date().toISOString();
        storeRealPreview(realPreviews, profile, { data: fresh, lastSuccessAt, stale: false });
        dispatch({ type: "loadError", message: null });
        dispatch({ type: "preview", value: fresh });
        setPreviewMode("real");
        setPreviewError(null);
        setPreviewStale(false);
        setLastRealSuccessAt(lastSuccessAt);
        setRefreshFeedback("updated");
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
        setLastRealSuccessAt(cached.lastSuccessAt);
        return { ok: false, kind: "fallback", preview: cached.data, error, lastSuccessAt: cached.lastSuccessAt };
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
      const error = e instanceof Error ? e.message : String(e);
      if (profile === currentProfile.current && requestId === previewRequest.current) {
        const cached = realPreviews.get(profile);
        setPreviewError(error);
        if (!mockPreview && cached) {
          dispatch({ type: "loadError", message: null });
          dispatch({ type: "preview", value: cached.data });
          setPreviewMode("real");
          setLastRealSuccessAt(cached.lastSuccessAt);
          setPreviewStale(cached.stale);
        } else {
          if (mockPreview) setPreviewMode("mock");
          setPreviewStale(cached?.stale ?? false);
        }
      }
      return { ok: false, kind: "error", error };
    }
  };

  const rememberRealPreview = (value: ReportPreview) => {
    if (value.mock) return;
    const lastSuccessAt = new Date().toISOString();
    storeRealPreview(realPreviews, profile, { data: value, lastSuccessAt, stale: false });
    setPreviewMode("real");
    setPreviewError(null);
    setPreviewStale(false);
    setLastRealSuccessAt(lastSuccessAt);
  };

  const invalidateRealPreview = () => {
    const cached = realPreviews.get(profile);
    if (cached) {
      storeRealPreview(realPreviews, profile, { ...cached, stale: true });
      setLastRealSuccessAt(cached.lastSuccessAt);
    }
    setPreviewError(null);
    setRefreshFeedback("idle");
    setPreviewMode(mockPreview ? "mock" : cached ? "real" : "structure");
    setPreviewStale(Boolean(cached));
  };

  return {
    ...state, profiles, setProfiles, currentProfile,
    listStatus, retryList: () => setListAttempt(n => n + 1),
    mockPreview, setMockPreview, previewMode, previewError, previewStale, lastRealSuccessAt, refreshFeedback,
    refreshRealPreview, rememberRealPreview, invalidateRealPreview,
    retryContext: () => { dispatch({ type: "fieldsLoading" }); setContextAttempt(n => n + 1); },
    retryLoad: () => { dispatch({ type: "loading" }); setReloadTick(tick => tick + 1); },
    setPreview: (value: SetStateAction<State["preview"]>) => dispatch({ type: "preview", value }),
    applyProfileMetrics: (full: ProfileData) => { ++contextVersion.current; dispatch({ type: "metrics", full }); },
    clearMetrics: () => { ++contextVersion.current; dispatch({ type: "metrics", full: null }); },
    applyProfileFields: (next: FieldDef[]) => { ++contextVersion.current; dispatch({ type: "fields", fields: next }); },
    switchProfile: (name: string) => {
      select({ type: "profile", first: "" });
      dispatch({ type: "switch", name });
    },
  };
}
