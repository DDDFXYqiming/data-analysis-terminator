import { useEffect, useState } from "react";
import type { ReportJob } from "../api";

function duration(seconds: number) {
  const s = Math.max(0, Math.floor(seconds));
  return s < 60 ? `${s} 秒` : `${Math.floor(s / 60)} 分 ${s % 60} 秒`;
}

export default function RunProgress({ job }: { job: ReportJob }) {
  const [now, setNow] = useState(() => Date.now() / 1000);
  const active = job.status === "running" || job.status === "queued";
  useEffect(() => {
    if (!active) return;
    const timer = window.setInterval(() => setNow(Date.now() / 1000), 1000);
    return () => window.clearInterval(timer);
  }, [active]);
  const start = job.startedAt ?? job.createdAt;
  const wait = now - (job.updatedAt ?? start);
  return (
    <div style={{ marginBottom: 12, overflowWrap: "anywhere" }}>
      <div>
        <strong>{job.stageLabel || (job.status === "queued" ? "排队中" : "报告任务")}</strong>
        {job.stage === "metrics" && !!job.total && ` · 已完成 ${job.done}/${job.total} 个指标`}
        {` · 已用时 ${duration((job.finishedAt ?? now) - start)}`}
      </div>
      {job.message && <div>{job.message}</div>}
      {active && <div className="run-confirm-dim">
        距上次进度更新 {duration(wait)}{wait >= 30 ? " · 仍在等待本步完成" : ""}
      </div>}
    </div>
  );
}
