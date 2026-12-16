import type { ProfilePlan } from "./api";

export type InvalidEdits = Record<string, { raw: string; error: string }>;
export type PlanReviewState = {
  plan: ProfilePlan;
  summary: string;
  open: boolean;
  touched: boolean;
  created: string | null;
  invalid?: InvalidEdits;
  supplement?: { plan: ProfilePlan; summary: string };
  restored?: boolean;
};

const maxAge = 24 * 60 * 60 * 1000;
const storageKey = (profile: string) => "terminator.design.v1/" + encodeURIComponent(profile);

function object(v: unknown): v is Record<string, unknown> {
  return !!v && typeof v === "object" && !Array.isArray(v);
}

function readable(value: unknown): value is ProfilePlan {
  return object(value) && typeof value.name === "string" && typeof value.title === "string"
    && Array.isArray(value.fields) && value.fields.every(f => object(f)
      && [f.name, f.type, f.role, f.alias ?? ""].every(v => typeof v === "string"))
    && Array.isArray(value.metrics) && value.metrics.every(object)
    && Array.isArray(value.chapters) && value.chapters.every(ch => object(ch)
      && Array.isArray(ch.sections) && ch.sections.every(object))
    && object(value.sections);
}

function includesOriginal(original: ProfilePlan, next: ProfilePlan) {
  const same = (a: unknown, b: unknown) => JSON.stringify(a) === JSON.stringify(b);
  const startsWith = (a: unknown[] = [], b: unknown[] = []) => same(a, b.slice(0, a.length));
  return original.name === next.name && original.title === next.title
    && startsWith(original.fields, next.fields) && startsWith(original.metrics, next.metrics)
    && Object.entries(original.sections ?? {}).every(([id, body]) => same(body, next.sections?.[id]))
    && (original.chapters ?? []).every((ch, i) => {
      const proposed = next.chapters?.[i];
      if (!object(ch) || !object(proposed) || !Array.isArray(ch.sections) || !Array.isArray(proposed.sections)) return false;
      return same(ch, { ...proposed, sections: proposed.sections.slice(0, ch.sections.length) });
    });
}

export function storeDesign(profile: string, value: PlanReviewState | null) {
  const key = storageKey(profile);
  try {
    if (!value || value.created) sessionStorage.removeItem(key);
    else {
      const { plan, summary, touched, invalid, supplement } = value;
      const raw = JSON.stringify({ at: Date.now(), profile, plan, summary, touched, invalid, supplement });
      if (raw.length > 800_000) throw new Error();
      sessionStorage.setItem(key, raw);
    }
    return true;
  } catch {
    try { sessionStorage.removeItem(key); } catch { return false; }
    return false;
  }
}

export function readDesign(profile: string): PlanReviewState | null {
  try {
    const raw = sessionStorage.getItem(storageKey(profile));
    if (!raw) return null;
    const entry = JSON.parse(raw);
    const { at, plan, summary, touched, invalid, supplement } = entry;
    if (entry.profile === profile && Number.isSafeInteger(at) && Date.now() >= at && Date.now() - at < maxAge
      && readable(plan) && typeof summary === "string" && typeof touched === "boolean"
      && (!invalid || (object(invalid) && Object.values(invalid).every(v =>
        object(v) && typeof v.raw === "string" && typeof v.error === "string")))
      && (!supplement || (!invalid && readable(supplement.plan) && typeof supplement.summary === "string"
        && includesOriginal(plan, supplement.plan)))) {
      return { plan, summary, touched, invalid, supplement, open: false, created: null, restored: true };
    }
  } catch {
    storeDesign(profile, null);
    return null;
  }
  storeDesign(profile, null);
  return null;
}

const fieldKeys = new Set(["field", "date_field", "group_field", "label_field", "value_field", "key_field",
  "content_field", "time_field", "entity_key", "time_key", "stats_field", "parent_field", "province_field",
  "object_field", "theme_field", "category_field", "category_two_field", "required_fields"]);

export function rebindField(metrics: Record<string, unknown>[], previous: string, name: string) {
  const replace = (value: unknown) => value === previous ? name : value;
  return metrics.map(m => Object.fromEntries(Object.entries(m).map(([key, value]) => [
    key, !fieldKeys.has(key) ? value : Array.isArray(value) ? value.map(replace) : replace(value),
  ])));
}
