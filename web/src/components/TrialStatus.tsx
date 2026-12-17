import { useEffect, useState } from "react";
import { Button } from "antd";
import { fetchPreviewProgress, type PreviewProgress } from "../api";

export default function TrialStatus({ profile, trial, cancel }: {
  profile: string;
  trial: { key: string; started: number; model: boolean; metric: string };
  cancel: () => void;
}) {
  const [progress, setProgress] = useState<PreviewProgress | null>(null);
  const [elapsed, setElapsed] = useState(0);
  const [offline, setOffline] = useState(false);
  useEffect(() => {
    const controller = new AbortController();
    const {signal} = controller;
    let poll = 0;
    const tick = async () => {
      try {
        const next = await fetchPreviewProgress(profile, trial.key, signal);
        if (signal.aborted) return;
        if (next) setProgress(next);
        setOffline(false);
      } catch {
        if (signal.aborted) return;
        setOffline(true);
      }
      poll = window.setTimeout(tick, 1600);
    };
    poll = window.setTimeout(tick, 450);
    const clock = window.setInterval(() => setElapsed(Math.floor((Date.now() - trial.started) / 1000)), 1000);
    return () => {
      controller.abort();
      window.clearTimeout(poll);
      window.clearInterval(clock);
    };
  }, [profile, trial]);
  const count = progress?.stage === "metrics" && progress.total ? ` · 已处理 ${progress.done}/${progress.total}` : "";
  const step = offline ? "暂时无法获取进度，正在重连" : progress?.message || "正在核对试跑范围";
  const time = elapsed < 60 ? `${elapsed} 秒` : `${Math.floor(elapsed / 60)} 分 ${elapsed % 60} 秒`;
  return <div className="report-status trial-status">
    <strong>试跑 · {trial.metric}</strong>
    <span role="status">{step}{count}</span>
    <span>已用 {time}{trial.model && " · 含模型分析，可能需要数分钟"}</span>
    <Button size="small" onClick={cancel}>取消试跑</Button>
  </div>;
}
