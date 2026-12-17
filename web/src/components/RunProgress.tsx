import { useEffect, useState } from "react";
import { CheckOutlined, CloseOutlined } from "@ant-design/icons";
import type { ReportJob, SourceCheck } from "../api";
import { Progress } from "antd";
import { remainingLabel, runPace } from "../runPace";
import { runProgressText } from "../runProgressText";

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

export default function RunProgress({ job, history, compact = false }: {
  job: ReportJob; history?: SourceCheck; compact?: boolean;
}) {
  const [pace, setPace] = useState(() => runPace(job, Date.now() / 1000, history));
  const [now, setNow] = useState(() => Date.now() / 1000);
  const active = job.status === "running" || job.status === "queued";
  useEffect(() => {
    if (!active) return;
    const timer = window.setInterval(() => setNow(Date.now() / 1000), 1000);
    return () => window.clearInterval(timer);
  }, [active]);
  useEffect(() => {
    setPace(previous => runPace(job, now, history, previous));
  }, [job, now, history]);
  const percent = job.status === "done" ? 100 : !active ? job.progress : Math.max(pace.percent, job.progress);
  const remaining = remainingLabel(pace.range);
  const stageElapsed = Math.max(0, now - (job.updatedAt ?? job.startedAt ?? job.createdAt));
  const model = job.stage === "metrics" && /^模型指标 /.test(job.message ?? "");
  const bar = <Progress className={compact ? "run-strip" : "run-progress"}
    percent={percent} showInfo={!compact} format={() => job.progress + "%"}
    status={job.status === "error" ? "exception" : job.status === "done" ? "success" : "active"}
    strokeColor={job.status === "error" ? undefined : "var(--primary)"} />;
  const phase = job.status === "done" ? phases.length
    : phases.findIndex(item => item.stages.includes(job.stage || job.status));
  const start = job.startedAt ?? job.createdAt;
  const copy = runProgressText(job, now);
  if (compact) return <span className="run-compact">
    <span>{copy.heading} · {job.progress}%</span>{bar}
    {remaining && <span className="run-confirm-dim">{remaining}</span>}
  </span>;
  return (
    <div style={{ marginBottom: 12, overflowWrap: "anywhere" }}>
      {bar}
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
        <strong>{copy.heading}</strong>
        {active && job.stage === "metrics" && !!job.total && ` · 已完成 ${job.done}/${job.total} 个指标`}
        {` · 已用时 ${duration((job.finishedAt ?? now) - start)}`}
      </div>
      {copy.info && <div>{copy.info}</div>}
      {active && (model || job.stage === "query" || job.stage === "docx") &&
        <div>{model ? "本次模型分析" : job.stage === "query" ? "本批查询" : "本次 Word 渲染"}已用 {duration(stageElapsed)}</div>}
      {active && remaining && <div className="run-confirm-dim">{remaining} · 仅供参考</div>}
      {active && <div className="run-confirm-dim" aria-live="polite">{copy.hint}</div>}
    </div>
  );
}
