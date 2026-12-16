import type { ReportPreview } from "./types";

type RealPreview = {
  data: ReportPreview;
  lastSuccessAt: string;
  stale: boolean;
};

const REAL_PREVIEW_CACHE_KEY = "dat.realPreviewCache.v1";
const LIMIT = 3;

export function loadRealPreviews() {
  try {
    const raw = sessionStorage.getItem(REAL_PREVIEW_CACHE_KEY);
    const values = raw ? JSON.parse(raw) as [string, RealPreview][] : [];
    return new Map(values.filter(([profile, value]) =>
      value?.data?.profile === profile && !value.data.mock && Array.isArray(value.data.chapters)
    ).slice(-LIMIT));
  } catch {
    return new Map<string, RealPreview>();
  }
}

function persistRealPreviews(cache: Map<string, RealPreview>) {
  const entries = [...cache];
  while (entries.length) {
    try {
      sessionStorage.setItem(REAL_PREVIEW_CACHE_KEY, JSON.stringify(entries));
      return;
    } catch (error) {
      if (!(error instanceof DOMException && error.name === "QuotaExceededError")) return;
      entries.shift();
    }
  }
  try { sessionStorage.removeItem(REAL_PREVIEW_CACHE_KEY); } catch {}
}

export function storeRealPreview(cache: Map<string, RealPreview>, profile: string, value: RealPreview) {
  if (value.data.mock || value.data.profile !== profile) return;
  cache.delete(profile);
  cache.set(profile, value);
  if (cache.size > LIMIT) cache.delete(cache.keys().next().value!);
  persistRealPreviews(cache);
}

export function forgetRealPreview(cache: Map<string, RealPreview>, profile: string) {
  if (cache.delete(profile)) persistRealPreviews(cache);
}
