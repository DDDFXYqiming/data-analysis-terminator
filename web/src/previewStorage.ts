import type { ReportPreview } from "./types";

type RealPreview = {
  data: ReportPreview;
  stale: boolean;
};

const REAL_PREVIEW_CACHE_KEY = "dat.realPreviewCache.v1";
const LIMIT = 3;

// A browser-open or restore time is not a real fetch. Old browser caches may
// contain lastSuccessAt, but only the server's timestamp in the receipt counts.
export function realPreviewFetchedAt(profile: string, data?: ReportPreview | null): string | null {
  const value = data?.previewFetchedAt;
  return data?.profile === profile && !data.mock && value && Number.isFinite(Date.parse(value)) ? value : null;
}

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
