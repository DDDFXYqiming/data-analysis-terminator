import { useCallback, useEffect, useReducer, useRef, useState } from "react";
import { message } from "antd";
import { fetchJob, fetchRecentJobs, readWhenBackendReady, resumeReportJob, stopReportJob, type JobSummary, type ReportJob } from "./api";
import type { ProfileMeta } from "./types";
import { classifyRunError } from "./runError";

interface RunState {
  job: ReportJob | null;
  phase: "idle" | "submitting" | "polling" | "finished";
  interrupt: string | null;
  open: boolean;
  confirm: boolean;
  artifact: { jobId: string | null; filename?: string } | null;
  recovered: Pick<JobSummary, "id" | "status" | "outputs" | "findingGaps"> | null;
  lostJobId: string | null;
}

const initial: RunState = {
  job: null, phase: "idle", interrupt: null, open: false, confirm: false, artifact: null,
  recovered: null, lostJobId: null,
};

const SUBMIT_KEY = "dat.lastSubmittedJob";
const terminal = (status: string) => ["done", "error", "cancelled"].includes(status);
const paused = (status: string) => status === "interrupted";
const active = (status: string) => ["queued", "running", "cancelling"].includes(status);

function recordSubmitted(profile: string, jobId: string): void {
  try {
    window.localStorage.setItem(SUBMIT_KEY + ":" + profile, JSON.stringify({ profile, jobId, at: Date.now() }));
  } catch {
  }
}

function readSubmitted(profile: string): string | null {
  try {
    const raw = window.localStorage.getItem(SUBMIT_KEY + ":" + profile) ?? window.localStorage.getItem(SUBMIT_KEY);
    if (!raw) return null;
    const parsed = JSON.parse(raw) as { profile?: string; jobId?: string };
    return parsed.profile === profile && parsed.jobId ? parsed.jobId : null;
  } catch {
    return null;
  }
}

function clearSubmitted(profile: string, jobId: string | null): void {
  if (!jobId || readSubmitted(profile) !== jobId) return;
  try {
    window.localStorage.removeItem(SUBMIT_KEY + ":" + profile);
    const legacy = window.localStorage.getItem(SUBMIT_KEY);
    if (legacy && (JSON.parse(legacy) as {profile?: string}).profile === profile) {
      window.localStorage.removeItem(SUBMIT_KEY);
    }
  } catch {
  }
}
type Action =
  | { type: "reset" | "start" | "close" | "closePreview" }
  | { type: "confirm" | "unconfirm" | "reopen" }
  | { type: "preview"; jobId: string | null; filename?: string }
  | { type: "job"; job: ReportJob }
  | { type: "recovered"; job: Pick<JobSummary, "id" | "status" | "outputs" | "findingGaps"> }
  | { type: "dismissRecovered" }
  | { type: "lost"; jobId: string }
  | { type: "interrupt"; error: string };

function reduce(state: RunState, action: Action): RunState {
  switch (action.type) {
    case "reset": return initial;
    case "confirm": return { ...state, confirm: true };
    case "unconfirm": return { ...state, confirm: false };
    case "start": return { ...initial, phase: "submitting", open: true };
    case "close": return { ...state, open: false };
    case "reopen": return { ...state, open: true };
    case "preview": return { ...state, artifact: { jobId: action.jobId, filename: action.filename } };
    case "closePreview": return { ...state, artifact: null };
    case "recovered": return { ...state, recovered: action.job };
    case "dismissRecovered": return { ...state, recovered: null };
    case "lost": return { ...state, lostJobId: action.jobId };
    case "interrupt": return { ...state, phase: "finished", interrupt: action.error, open: true };
    case "job": {
      if (state.job?.id === action.job.id) {
        if (terminal(state.job.status) && !terminal(action.job.status)) return state;
        if (state.job.status === "cancelling" && ["queued", "running"].includes(action.job.status)) return state;
      }
      const interrupted = paused(action.job.status);
      const finished = terminal(action.job.status) || interrupted;
      return { ...state, job: action.job, interrupt: null, phase: finished ? "finished" : "polling",
        open: state.open || interrupted };
    }
  }
}

// A homepage has no selected profile after reload. Consult only this browser's
// saved job IDs for still-listed profiles, then let the existing owner check
// return the interruption. A local pointer alone is never evidence of one.
export function useHomeInterruptions(profiles: ProfileMeta[], visible: boolean, currentJob?: ReportJob | null) {
  const [jobs, setJobs] = useState<ReportJob[]>([]);
  useEffect(() => {
    if (!visible) return;
    const controller = new AbortController();
    const signal = controller.signal;
    const saved = profiles.flatMap(({ name }) => {
      const id = readSubmitted(name);
      return id ? [{ name, id }] : [];
    });
    setJobs([]);
    const check = async () => {
      for (let i = 0; i < saved.length && !signal.aborted; i += 4) {
        const batch = await Promise.all(saved.slice(i, i + 4).map(async ({ name, id }) => {
          try {
            const job = await readWhenBackendReady(() => fetchJob(id, signal), signal);
            return job.profile === name && job.status === "interrupted" ? job : null;
          } catch { return null; }
        }));
        if (!signal.aborted) setJobs(previous => [...previous, ...batch.flatMap(job => job ? [job] : [])]);
      }
    };
    void check();
    return () => controller.abort();
  }, [profiles, visible, currentJob?.id, currentJob?.status]);
  const other = jobs.filter(job => job.profile !== currentJob?.profile);
  return currentJob?.status === "interrupted" ? [currentJob, ...other] : other;
}

export function useReportRun(profile: string) {
  const [state, dispatch] = useReducer(reduce, initial);
  const epoch = useRef(0);
  const timer = useRef<number | undefined>(undefined);
  const reads = useRef(new AbortController());
  const stop = useCallback(() => {
    reads.current.abort();
    reads.current = new AbortController();
    epoch.current++;
    window.clearTimeout(timer.current);
    timer.current = undefined;
  }, []);
  useEffect(() => stop, [stop]);
  const running = state.phase === "submitting" || state.phase === "polling";
  const phaseRef = useRef(state.phase);
  phaseRef.current = state.phase;
  const submitLock = useRef(false);

  useEffect(() => {
    if (!profile) return;
    submitLock.current = false;
    let alive = true;
    const epochAtStart = epoch.current;
    readWhenBackendReady(() => fetchRecentJobs(profile), reads.current.signal)
      .then(({ jobs }) => {
        if (!alive || epoch.current !== epochAtStart) return;
        if (phaseRef.current !== "idle") return;
        const remembered = readSubmitted(profile);
        const current = remembered || jobs.find((job) => active(job.status))?.id;
        if (!current) {
          const finished = jobs.find((job) => terminal(job.status));
          if (finished) {
            clearSubmitted(profile, finished.id);
            dispatch({ type: "recovered", job: finished });
            return;
          }
          return;
        }
        const tick = async () => {
          if (epoch.current !== epochAtStart) return;
          try {
            const job = await readWhenBackendReady(() => fetchJob(current), reads.current.signal);
            if (epoch.current !== epochAtStart) return;
            if (terminal(job.status)) clearSubmitted(profile, job.id);
            dispatch({ type: "job", job });
            if (!terminal(job.status) && !paused(job.status)) timer.current = window.setTimeout(tick, 1200);
          } catch {
            if (epoch.current === epochAtStart) {
              if (remembered) dispatch({type: "lost", jobId: remembered});
              else dispatch({type: "interrupt", error: "无法获取原任务进度，它可能已结束"});
            }
          }
        };
        void tick();
      })
      .catch(() => {});
    return () => { alive = false; };
  }, [profile]);

  const handleRun = () => {
    if (state.phase === "submitting" || state.phase === "polling" || state.job?.status === "interrupted") {
      dispatch({ type: "reopen" });
      return;
    }
    dispatch({ type: "confirm" });
  };

  const submitRun = async (start: () => Promise<string>) => {
    if (submitLock.current) return;
    if (running) return;
    submitLock.current = true;
    stop();
    const current = epoch.current;
    dispatch({ type: "start" });
    const fail = (prefix: string, error: unknown) => {
      if (current !== epoch.current) return;
      const detail = `${prefix}：${error instanceof Error ? error.message : String(error)}`;
      dispatch({ type: "interrupt", error: detail });
      message.error(detail);
      submitLock.current = false;
    };
    try {
      const jobId = await start();
      if (current !== epoch.current) return;
      recordSubmitted(profile, jobId);
      const tick = async () => {
        if (current !== epoch.current) return;
        try {
          const job = await readWhenBackendReady(() => fetchJob(jobId), reads.current.signal);
          if (current !== epoch.current) return;
          if (terminal(job.status)) clearSubmitted(profile, job.id);
          dispatch({ type: "job", job });
          if (job.status === "done" || job.status === "cancelled" || paused(job.status)) {
            submitLock.current = false;
          } else if (job.status === "error") {
            message.error(`生成失败（${classifyRunError(job.error ?? "").title}）`);
            submitLock.current = false;
          } else {
            timer.current = window.setTimeout(tick, 1200);
          }
        } catch (error) {
          fail("无法获取进度，后台任务可能仍在运行", error);
        }
      };
      void tick();
    } catch (error) {
      fail("启动失败", error);
    }
  };

  const continueRun = async () => {
    const job = state.job;
    if (job?.status !== "interrupted" || !job.canResume) return;
    try {
      await resumeReportJob(job.id, "continue");
    } catch (failure) {
      message.error(failure instanceof Error ? failure.message : String(failure));
      return;
    }
    await submitRun(async () => job.id);
  };
  const restartRun = async () => {
    const job = state.job;
    if (job?.status !== "interrupted") return;
    await submitRun(async () => {
      const newJob = await resumeReportJob(job.id, "restart");
      return newJob.id;
    });
  };
  const stopRun = async (jobId: string) => {
    if (state.job?.id !== jobId) throw new Error("报告任务已切换，请重新确认");
    const current = epoch.current;
    const job = await stopReportJob(jobId);
    if (current !== epoch.current) return;
    if (terminal(job.status)) {
      clearSubmitted(profile, job.id);
      submitLock.current = false;
    }
    dispatch({ type: "job", job });
  };
  return {
    running, handleRun, submitRun, stopRun, continueRun, restartRun,
    runJob: state.job, runOpen: state.open, runError: state.interrupt,
    confirmOpen: state.confirm,
    cancelConfirm: () => dispatch({ type: "unconfirm" }),
    recovered: state.recovered,
    dismissRecovered: () => dispatch({ type: "dismissRecovered" }),
    lostJobId: state.lostJobId,
    ackLost: () => { clearSubmitted(profile, state.lostJobId); submitLock.current = false; dispatch({ type: "reset" }); },
    artifactOpen: state.artifact !== null, artifactJobId: state.artifact?.jobId ?? null,
    resetRunState: () => { stop(); submitLock.current = false; dispatch({ type: "reset" }); },
    closeRun: () => dispatch({ type: "close" }),
    reopenRun: () => dispatch({ type: "reopen" }),
    artifactFile: state.artifact?.filename,
    showArtifact: (jobId: string | null, filename?: string) => dispatch({ type: "preview", jobId, filename }),
    closeArtifact: () => dispatch({ type: "closePreview" }),
  };
}
