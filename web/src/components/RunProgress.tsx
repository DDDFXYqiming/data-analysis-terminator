import { useEffect, useState } from "react";
import { CheckOutlined, CloseOutlined } from "@ant-design/icons";
import type { ReportJob } from "../api";

const phases = [
  { label: "准备数据", stages: ["queued", "profile", "plan", "query"] },
  { label: "分析数据", stages: ["metrics", "narrative"] },
  { label: "生成文件", stages: ["markdown", "html", "docx", "xlsx"] },
  { label: "整理结果", stages: ["manifest", "done"] },
];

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
  const phase = job.status === "done" ? phases.length
    : phases.findIndex(item => item.stages.includes(job.stage || job.status));
  const start = job.startedAt ?? job.createdAt;
  const wait = now - (job.updatedAt ?? start);
  return (
    <div style={{ marginBottom: 12, overflowWrap: "anywhere" }}>
      {phase >= 0 && (
        <ol className="run-phases" aria-label="生成步骤">
          {phases.map(({ label }, i) => {
            const status = i < phase ? "done" : i !== phase ? "waiting" : active ? "current" : "error";
            const state = { done: "完成", waiting: "等待", current: "进行中", error: "中断" }[status];
            return (
              <li key={label} data-state={status} aria-current={status === "current" ? "step" : undefined}>
                <span className="phase-mark" aria-label={state}>
                  {status === "done" ? <CheckOutlined /> : status === "error" ? <CloseOutlined /> : i + 1}
                </span>
                {label}
              </li>
            );
          })}
        </ol>
      )}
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
