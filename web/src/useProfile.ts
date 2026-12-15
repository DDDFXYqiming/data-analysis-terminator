import { useEffect, useReducer, useRef, useState, type SetStateAction } from "react";
import { message } from "antd";
import { fetchModules, fetchPreview, fetchProfile, fetchProfiles } from "./api";
import type { ModuleSchema, ProfileMeta, ReportPreview } from "./types";
import type { FieldDef } from "./components/FieldsTab";
import type { useEditorSelection } from "./useEditorSelection";

type ProfileData = Awaited<ReturnType<typeof fetchProfile>>;

/**
 * 字段池里的一个字段。
 *
 * 只取 `type` —— 新建指标时判断「这个 field 参数能不能选这一列」用得到：
 * 时间轴要 datetime，分组要 string。`role` 在前端不需要，分组候选由
 * `groupFields` 单独给。
 */
export type PoolField = { name: string; type: string; alias?: string };

function poolFields(full: ProfileData | null): PoolField[] {
  const data = full?.parts.data as { required_fields?: unknown; field_types?: unknown } | null | undefined;
  const names = Array.isArray(data?.required_fields) ? data.required_fields : [];
  const types = (data?.field_types && typeof data.field_types === "object" ? data.field_types : {}) as Record<string, unknown>;
  /*
   * 只认字段池（`required_fields` + `field_types` 都在）。
   * 老档案没有 field_types，或干脆是手写 YAML —— 这时返回空，
   * 前端退回自由输入框，而不是猜字段名。
   */
  const aliases = new Map(full?.fields?.map(f => [f.name, f.alias]));
  return names
    .filter((name): name is string => typeof name === "string" && !!name.trim())
    .map((name) => ({ name, alias: aliases.get(name), type: typeof types[name] === "string" ? String(types[name]) : "string" }));
}

type Metrics = {
  fields: FieldDef[];
  groupFields: string[];
  poolFields: PoolField[];
  profileMetrics: { id: string; module?: string; title?: string; field?: string }[];
  metricDefs: Record<string, Record<string, unknown>>;
};
const emptyMetrics: Metrics = { fields: [], groupFields: [], poolFields: [], profileMetrics: [], metricDefs: {} };
type State = Metrics & { profile: string; preview: ReportPreview | null; loading: boolean; fieldsStatus: "loading" | "ready" | "error"; loadError: string | null };
type Action =
  | { type: "switch"; name: string }
  | { type: "metrics"; full: ProfileData | null }
  | { type: "preview"; value: SetStateAction<State["preview"]> }
  | { type: "loaded" }
  | { type: "loadError"; message: string | null }
  | { type: "fieldsError" }
  | { type: "fields"; fields: FieldDef[] };

function initial(profile: string): State {
  return { profile, loading: !!profile, fieldsStatus: "loading", preview: null, loadError: null, ...emptyMetrics };
}

function reduce(state: State, action: Action): State {
  switch (action.type) {
    case "switch": return state.profile === action.name ? state : initial(action.name);
    case "preview": return { ...state, preview: typeof action.value === "function" ? action.value(state.preview) : action.value };
    case "loaded": return { ...state, loading: false };
    case "loadError": return { ...state, loadError: action.message };
    // 保存字段后局部更新，避免整页重取把用户正在编辑的其他草稿冲掉
    case "fieldsError": return { ...state, fieldsStatus: "error" };
    case "fields": return { ...state, fields: action.fields, fieldsStatus: "ready" };
    case "metrics": {
      if (!action.full) return { ...state, ...emptyMetrics };
      const part = action.full.parts.metrics as { metrics?: Record<string, unknown>[] } | undefined;
      const list = Array.isArray(part?.metrics) ? part.metrics.filter((m) => m?.id) : [];
      return {
        ...state, fieldsStatus: "ready", groupFields: action.full.groupFields ?? [],
        fields: action.full.fields ?? [],
        poolFields: poolFields(action.full),
        /* #25：下拉要显示中文名 —— 带上 title（指标自己起的名）和 field（绑定的字段，用来区分同模块的多个指标） */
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
  // 直接使用 URL 中的档案，避免启动时额外请求另一份报告。
  const [state, dispatch] = useReducer(reduce, undefined, () => initial(new URLSearchParams(location.search).get("profile") ?? ""));
  const { profile } = state;
  const currentProfile = useRef(profile);
  currentProfile.current = profile;
  const [listStatus, setListStatus] = useState<"loading" | "ready" | "error">("loading");
  const [listAttempt, setListAttempt] = useState(0);
  const [profiles, setProfiles] = useState<ProfileMeta[]>([]);
  const [modules, setModules] = useState<ModuleSchema[]>([]);
  const [moduleStatus, setModuleStatus] = useState<"loading" | "ready" | "error">("loading");
  const [moduleAttempt, setModuleAttempt] = useState(0);

  useEffect(() => {
    let cancelled = false;
    setModuleStatus("loading");
    fetchModules().then(({ modules }) => {
      if (cancelled) return;
      setModules(modules);
      setModuleStatus("ready");
    }).catch(() => {
      if (!cancelled) setModuleStatus("error");
    });
    return () => { cancelled = true; };
  }, [moduleAttempt]);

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
      if (currentProfile.current) message.error("无法获取档案列表，请检查后端服务");
    });
    return () => { cancelled = true; };
  }, [listAttempt]);

  const [reloadTick, setReloadTick] = useState(0);
  /*
   * #59：顶栏「用示例数据预览」开关。打开时 preview 请求带 mock=true ——
   * 后端整份返回示例数据，不碰 ES；状态落 localStorage，刷新后还在。
   */
  const [mockPreview, setMockPreviewState] = useState<boolean>(() => {
    try { return localStorage.getItem("dat.mockPreview") === "1"; } catch { return false; }
  });
  const setMockPreview = (on: boolean) => {
    setMockPreviewState(on);
    try { localStorage.setItem("dat.mockPreview", on ? "1" : "0"); } catch { /* ignore */ }
    setReloadTick((t) => t + 1);
  };

  useEffect(() => {
    if (!profile) return;
    let cancelled = false;
    fetchProfile(profile).then((full) => {
      if (!cancelled) dispatch({ type: "metrics", full });
    }).catch(() => {
      if (cancelled) return;
      dispatch({ type: "fieldsError" });
      message.warning("未能加载指标定义，暂时无法浏览候选");
    });
    fetchPreview(profile, false, !mockPreview, mockPreview).then((data) => {
      if (cancelled) return;
      dispatch({ type: "loadError", message: null });
      dispatch({ type: "preview", value: data });
      select({ type: "profile", first: data.chapters.flatMap((c) => c.sections)[0]?.id ?? "" });
    }).catch((e) => {
      if (cancelled) return;
      dispatch({ type: "loadError", message: e.message });
    }).finally(() => {
      if (!cancelled) dispatch({ type: "loaded" });
    });
    return () => { cancelled = true; };
  }, [profile, select, reloadTick, mockPreview]);

  return {
    ...state, profiles, setProfiles, currentProfile, modules, moduleStatus,
    listStatus, retryList: () => setListAttempt(n => n + 1),
    mockPreview, setMockPreview,
    retryModules: () => setModuleAttempt(n => n + 1),
    retryLoad: () => setReloadTick((tick) => tick + 1),
    setPreview: (value: SetStateAction<State["preview"]>) => dispatch({ type: "preview", value }),
    applyProfileMetrics: (full: ProfileData) => dispatch({ type: "metrics", full }),
    clearMetrics: () => dispatch({ type: "metrics", full: null }),
    applyProfileFields: (next: FieldDef[]) => dispatch({ type: "fields", fields: next }),
    switchProfile: (name: string) => {
      select({ type: "profile", first: "" });
      dispatch({ type: "switch", name });
    },
  };
}
