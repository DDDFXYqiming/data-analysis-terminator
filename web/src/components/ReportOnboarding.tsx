import { useEffect, useState } from "react";
import { checkProfileSource, fetchEditorContext } from "../api";
import type { ProfileMeta } from "../types";

export type OnboardingAction = "source" | "import" | "catalog" | "generate";
const key = "dat.home.onboarding.open";
const savedPreference = () => {
  try {
    const stored = localStorage.getItem(key);
    return stored === null ? null : stored === "1";
  } catch { return null; }
};

type Readiness = { profile: string; source?: boolean; data?: boolean; metrics?: boolean; readOnly?: boolean };
export function ReportOnboarding({ target, visible, generated, onAction }: {
  target?: ProfileMeta;
  visible: boolean;
  generated: Set<string> | null;
  onAction: (action: OnboardingAction, profile?: string, configured?: boolean) => void;
}) {
  const [preference, setPreference] = useState(savedPreference);
  const [readiness, setReadiness] = useState<Readiness>();
  const profile = target?.name;
  const complete = profile ? generated?.has(profile) : false;
  const open = preference ?? (!profile || complete === false);
  useEffect(() => {
    if (!visible || !open || !profile) return;
    const controller = new AbortController();
    const { signal } = controller;
    setReadiness({ profile });
    void checkProfileSource(profile, { includeStats: false, signal }).then(info => {
      if (signal.aborted || info.profile !== profile) return;
      const source = info.engine === "duckdb" || Boolean(info.index);
      const data = info.engine === "duckdb" ? Boolean(info.dataset?.version)
        : info.reachable && info.indexExists === true ? true : info.indexExists === false ? false : undefined;
      setReadiness(previous => ({ ...previous, profile, source, data, readOnly: info.readOnly }));
    }).catch(() => { /* An unavailable source is not a completed or a missing step. */ });
    void fetchEditorContext(profile).then(info => {
      if (signal.aborted) return;
      const metrics = info.parts.metrics?.metrics;
      setReadiness(previous => ({ ...previous, profile, metrics: Array.isArray(metrics) && metrics.some(metric =>
        metric && typeof metric === "object" && typeof metric.id === "string" && metric.id) }));
    }).catch(() => {});
    return () => controller.abort();
  }, [profile, visible, open, complete]);

  const read = readiness?.profile === profile ? readiness : undefined;
  const steps = [
    { key: "source", title: "配数据源", button: !profile ? "创建方案并选数据源" : read?.source === false ? "去配置数据源" : "查看数据源",
      done: profile ? read?.source : false },
    { key: "import", title: "导入数据", button: read?.readOnly ? "查看已连接数据" : "去导入数据",
      done: profile ? read?.data : false },
    { key: "catalog", title: "挑选模块", button: "打开模块库", done: profile ? read?.metrics : false },
    { key: "generate", title: "生成报告", button: "去生成报告", done: complete },
  ] as const;
  const current = steps.findIndex(step => step.done !== true);
  return <section className="report-onboarding" aria-labelledby="report-onboarding-title">
    <div className="report-onboarding-title">
      <strong id="report-onboarding-title">新手引导</strong>
      {!open && <span>配数据源 → 导入数据 → 挑选模块 → 生成报告</span>}
      <button type="button" aria-expanded={open} aria-controls="report-onboarding-steps" onClick={() => {
        setPreference(!open);
        try { localStorage.setItem(key, open ? "0" : "1"); } catch {}
      }}>{open ? "收起引导" : "展开引导"}</button>
    </div>
    <div id="report-onboarding-steps" hidden={!open}>
      <p>{target ? `以「${target.description || target.name}」为准` : "从第一份报告开始。也可以先逛逛模块库。"}</p>
      <ol>
        {steps.map((step, index) => <li key={step.key} aria-current={index === current ? "step" : undefined}>
          <span className="guide-number" aria-hidden="true">{step.done ? "✓" : index + 1}</span>
          <div>
            <strong>{step.title}</strong>
            <span className="guide-state">{step.done ? "已完成" : step.done === undefined ? "未核实" : index === current ? "当前步骤" : "待完成"}</span>
            <button type="button" onClick={() => onAction(step.key, profile, read?.source)}>{step.button}</button>
          </div>
        </li>)}
      </ol>
    </div>
  </section>;
}
