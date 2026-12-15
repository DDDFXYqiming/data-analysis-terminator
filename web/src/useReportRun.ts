import { useCallback, useEffect, useReducer, useRef } from "react";
import { message } from "antd";
import { fetchJob, fetchRecentJobs, type ReportJob } from "./api";
import { classifyRunError } from "./runError";

interface RunState {
  job: ReportJob | null;
  phase: "idle" | "submitting" | "polling" | "finished";
  interrupt: string | null;
  /** 进度弹窗开着没有 */
  open: boolean;
  confirm: boolean;
  artifact: { jobId: string | null; filename?: string } | null;
  recovered: { id: string; status: string; outputs: number } | null;
  lostJobId: string | null;
}

const initial: RunState = {
  job: null, phase: "idle", interrupt: null, open: false, confirm: false, artifact: null,
  recovered: null, lostJobId: null,
};

/** 本机记下「为哪个档案提交过任务」。服务重启后靠它判断该不该提示。 */
const SUBMIT_KEY = "dat.lastSubmittedJob";

function recordSubmitted(profile: string, jobId: string): void {
  try {
    window.localStorage.setItem(SUBMIT_KEY, JSON.stringify({ profile, jobId, at: Date.now() }));
  } catch {
    // 隐私模式 / 配额满：记不住就算了，只是少一条提示，不影响主流程。
  }
}

function readSubmitted(profile: string): string | null {
  try {
    const raw = window.localStorage.getItem(SUBMIT_KEY);
    if (!raw) return null;
    const parsed = JSON.parse(raw) as { profile?: string; jobId?: string };
    return parsed.profile === profile && parsed.jobId ? parsed.jobId : null;
  } catch {
    return null;
  }
}

function clearSubmitted(): void {
  try {
    window.localStorage.removeItem(SUBMIT_KEY);
  } catch {
    /* 同上 */
  }
}
type Action =
  | { type: "reset" | "start" | "close" | "closePreview" }
  | { type: "confirm" | "unconfirm" | "reopen" }
  | { type: "preview"; jobId: string | null; filename?: string }
  | { type: "job"; job: ReportJob }
  /** 刷新后看到的「上一次已完成」的摘要：只记状态，**不打开弹窗** */
  | { type: "recovered"; job: { id: string; status: string; outputs: number } }
  | { type: "dismissRecovered" }
  /** 记录彻底没了（服务重启过），只有本机记着的那个 id */
  | { type: "lost"; jobId: string }
  | { type: "interrupt"; error: string };

function reduce(state: RunState, action: Action): RunState {
  switch (action.type) {
    case "reset": return initial;
    case "confirm": return { ...state, confirm: true };
    // 取消核对：不产生任何任务，状态回到干净。
    case "unconfirm": return { ...state, confirm: false };
    case "start": return { ...initial, phase: "submitting", open: true };
    case "close": return { ...state, open: false };
    case "reopen": return { ...state, open: true };
    case "preview": return { ...state, artifact: { jobId: action.jobId, filename: action.filename } };
    case "closePreview": return { ...state, artifact: null };
    // 只记痕迹，open 保持 false —— 刷新不该弹窗。
    case "recovered": return { ...state, recovered: action.job };
    case "dismissRecovered": return { ...state, recovered: null };
    case "lost": return { ...state, lostJobId: action.jobId };
    case "interrupt": return { ...state, phase: "finished", interrupt: action.error, open: true };
    case "job": {
      const finished = action.job.status === "done" || action.job.status === "error";
      return { ...state, job: action.job, phase: finished ? "finished" : "polling" };
    }
  }
}

export function useReportRun(profile: string) {
  const [state, dispatch] = useReducer(reduce, initial);
  const epoch = useRef(0);
  const timer = useRef<number | undefined>(undefined);
  const stop = useCallback(() => {
    epoch.current++;
    window.clearTimeout(timer.current);
    timer.current = undefined;
  }, []);
  useEffect(() => stop, [stop]);
  const running = state.phase === "submitting" || state.phase === "polling";
  /** 给异步回调读的「当前阶段」—— 闭包里的 state 是快照，会过期。 */
  const phaseRef = useRef(state.phase);
  phaseRef.current = state.phase;
  const submitLock = useRef(false);

  useEffect(() => {
    if (!profile) return;
    // 换档案等于换一个任务上下文：旧档案的提交锁不能带过来，否则
    // 「切到 B 之后 A 的锁还卡着，B 一次都跑不了」。
    submitLock.current = false;
    let alive = true;
    const epochAtStart = epoch.current;
    fetchRecentJobs(profile)
      .then(({ jobs }) => {
        if (!alive || epoch.current !== epochAtStart) return;
        // 交接时如果用户已经自己发起了任务，别覆盖。
        // 读 ref 而不是闭包里的 state：effect 只在 profile 变化时跑，
        // 闭包捕获的 state 是那一刻的快照，之后用户点「确认运行」它不会更新。
        if (phaseRef.current !== "idle") return;
        const active = jobs.find((job) => job.status === "queued" || job.status === "running");
        if (!active) {
          const finished = jobs.find((job) => job.status === "done" || job.status === "error");
          if (finished) {
            dispatch({ type: "recovered", job: finished });
            return;
          }
          // 连记录都没有 = 服务重启过（任务表在内存里）。
          //
          // 只在**这个浏览器确实提交过任务**时才提示 —— 靠 localStorage
          // 里留下的 id 判断。否则每次刷新都会多一条「记录丢了」，对没跑过
          // 报告的人是纯噪音。
          const submitted = readSubmitted(profile);
          if (submitted) {
            dispatch({ type: "lost", jobId: submitted });
          }
          return;
        }
        const tick = async () => {
          if (epoch.current !== epochAtStart) return;
          try {
            const job = await fetchJob(active.id);
            if (epoch.current !== epochAtStart) return;
            dispatch({ type: "job", job });
            if (job.status !== "done" && job.status !== "error") {
              timer.current = window.setTimeout(tick, 1200);
            }
          } catch {
            // 拉不到就停手，别把顶栏卡在「生成中」骗人。
            if (epoch.current === epochAtStart) dispatch({ type: "interrupt", error: "无法获取原任务进度，它可能已结束" });
          }
        };
        void tick();
      })
      .catch(() => {});
    return () => { alive = false; };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [profile]);

  const handleRun = () => {
    if (state.phase === "submitting" || state.phase === "polling") {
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
      // 任务已经结束（失败），允许下一次提交。
      submitLock.current = false;
    };
    try {
      const jobId = await start();
      if (current !== epoch.current) return;
      recordSubmitted(profile, jobId);
      const tick = async () => {
        if (current !== epoch.current) return;
        try {
          const job = await fetchJob(jobId);
          if (current !== epoch.current) return;
          dispatch({ type: "job", job });
          if (job.status === "done") {
            message.success(`生成完成，产物 ${job.outputs.length} 个`);
            submitLock.current = false; // 跑完了，可以再跑下一次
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

  return {
    running, handleRun, submitRun,
    runJob: state.job, runOpen: state.open, runError: state.interrupt,
    confirmOpen: state.confirm,
    /** 取消核对：不产生任务 */
    cancelConfirm: () => dispatch({ type: "unconfirm" }),
    recovered: state.recovered,
    dismissRecovered: () => dispatch({ type: "dismissRecovered" }),
    lostJobId: state.lostJobId,
    /** 用户已经知道记录丢了：清掉本机标记，别再提 */
    ackLost: () => { clearSubmitted(); submitLock.current = false; dispatch({ type: "reset" }); },
    artifactOpen: state.artifact !== null, artifactJobId: state.artifact?.jobId ?? null,
    // 重置时要一起解锁 —— 否则「任务被外部清掉」之后按钮永远点不动。
    resetRunState: () => { stop(); submitLock.current = false; dispatch({ type: "reset" }); },
    closeRun: () => dispatch({ type: "close" }),
    /** 重开进度窗（不是再跑一次）—— 中断后看原因、跑着时回原任务都用它 */
    reopenRun: () => dispatch({ type: "reopen" }),
    artifactFile: state.artifact?.filename,
    showArtifact: (jobId: string | null, filename?: string) => dispatch({ type: "preview", jobId, filename }),
    closeArtifact: () => dispatch({ type: "closePreview" }),
  };
}
