import type { ReportJob, SourceCheck } from "./api";

const ceilings: Record<string, number> = {
  profile: 7, plan: 8, query: 14, metrics: 74, narrative: 81,
  markdown: 84, html: 87, docx: 91, xlsx: 96, manifest: 99,
};

export type Pace = { percent: number; range?: [number, number] };
export function runPace(job: ReportJob, now: number, history?: SourceCheck, previous?: Pace): Pace {
  if (job.status === "done") return { percent: 100 };
  const real = Math.min(99, Math.max(0, job.progress));
  if (job.status !== "running") return { percent: real };
  const elapsed = Math.max(0, now - (job.startedAt ?? job.createdAt));
  const step = Math.max(0, now - (job.updatedAt ?? job.startedAt ?? job.createdAt));
  const max = ceilings[job.stage ?? ""] ?? real;
  const headroom = job.stage === "query" ? 5 : job.stage === "metrics" && job.total ? Math.min(60 / job.total, 4) : 3;
  const ceiling = Math.min(max, real + headroom);
  const drift = Math.max(0, ceiling - real) * (1 - Math.exp(-step / 35));
  const percent = Math.min(99, Math.max(real + drift, previous?.percent ?? real));
  const historical = history?.profile === job.profile && history.estimatedSeconds;
  const bounds = history?.timingRangeSeconds;
  const measured = job.stage === "metrics" && (job.done ?? 0) >= 3 && elapsed >= 8 && real > 15;
  if (!historical && !measured && !previous?.range) return { percent };
  const pace = measured ? elapsed * (100 - real) / real : null;
  const baseline = historical ? Math.max(0, historical - elapsed) : pace;
  const blend = baseline == null ? null : pace == null ? baseline : (baseline + pace) / 2;
  if (blend == null) return { percent, range: previous?.range };
  const spread = Math.max(2, blend * .2, historical && bounds ? (bounds[1] - bounds[0]) / 2 : 0);
  const low = Math.max(0, Math.floor(blend - spread));
  const high = blend === 0 ? 0 : Math.ceil(blend + spread);
  return { percent, range: [Math.min(low, previous?.range?.[0] ?? low), Math.min(high, previous?.range?.[1] ?? high)] };
}

export function remainingLabel(range: Pace["range"]) {
  if (!range) return "";
  const [lo, hi] = range;
  if (!hi) return "预计用时已接近或超出参考范围，按实际进度更新";
  if (!lo) return hi < 60 ? `预计还需约 ${hi} 秒以内` : `预计还需约 ${Math.ceil(hi / 60)} 分钟以内`;
  if (hi < 60) return `预计还需 ${lo}–${hi} 秒`;
  if (lo < 60) return `预计还需 ${lo} 秒至 ${Math.ceil(hi / 60)} 分钟`;
  return `预计还需 ${Math.floor(lo / 60)}–${Math.ceil(hi / 60)} 分钟`;
}
