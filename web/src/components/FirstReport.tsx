import { useEffect, useState } from "react";
import { Button } from "antd";
import { CheckOutlined, DownOutlined, UpOutlined } from "@ant-design/icons";
import { checkProfileSource } from "../api";

type Props = {
  profile: string;
  sample: boolean;
  importVersion: number;
  hasChapter: boolean;
  hasSection: boolean;
  hasContent: boolean;
  disabled: boolean;
  running: boolean;
  onImport: () => void;
  onStructure: () => void;
  onContent: () => void;
  onRun: () => void;
};

export default function FirstReport({
  profile, sample, importVersion, hasChapter, hasSection, hasContent, disabled, running,
  onImport, onStructure, onContent, onRun,
}: Props) {
  const [collapsed, setCollapsed] = useState(false);
  const [source, setSource] = useState<"checking" | "empty" | "ready" | "offline">("checking");
  useEffect(() => {
    let live = true;
    if (sample) return;
    setSource("checking");
    checkProfileSource(profile).then(result => {
      if (!live) return;
      if (!result.reachable) setSource("offline");
      else setSource(result.indexExists && (result.matchedRows ?? 0) > 0 ? "ready" : "empty");
    }).catch(() => { if (live) setSource("offline"); });
    return () => { live = false; };
  }, [profile, importVersion, sample]);

  const ready = !sample && source === "ready";
  const steps = [
    { title: "准备数据", done: ready, action: onImport },
    { title: "添加章节", done: hasSection, action: onStructure },
    { title: "添加内容", done: hasContent, action: onContent },
    { title: "生成报告", done: false, action: onRun },
  ];
  const next = steps.findIndex(step => !step.done);
  const hint = [
    sample ? "正在使用示例数据，关闭示例预览后可核对数据源。" :
      source === "checking" ? "正在检查可用数据…" :
      source === "offline" ? "数据源暂时不可用，可先编排章节和内容。" :
      "导入 Excel 或 CSV，准备第一份报告的数据。",
    hasChapter ? "在章节里添加一个小节来放置正文。" : "为报告建立第一章和小节。",
    "选择指标并添加表格或图表。还没有指标时，先点「新建指标」。",
    "正文已就绪，核对运行范围后生成第一份报告。",
  ][next];
  const label = ["导入数据", hasChapter ? "编辑模板 · 加小节" : "编辑模板 · 建章节", "编辑模板 · 加内容", "生成报告"][next];
  return (
    <section className="first-report" aria-label="第一份报告进度">
      <div className="first-report-head">
        <strong>第一份报告</strong>
        <span>还剩 {steps.filter(step => !step.done).length} 步</span>
        <button type="button" aria-expanded={!collapsed} onClick={() => setCollapsed(!collapsed)}>
          {collapsed ? <>展开步骤 <DownOutlined /></> : <>收起步骤 <UpOutlined /></>}
        </button>
      </div>
      {!collapsed && <>
        <ol>{steps.map(({ title, action, done }, i) =>
          <li key={title}>
            <button type="button" title={i === 1 || i === 2 ? "进入编辑模板" : undefined}
              onClick={action} disabled={disabled || running || (i === 2 && !hasSection)}
              data-done={done} aria-current={i === next ? "step" : undefined}>
              <span>{done ? <CheckOutlined /> : i + 1}</span>{title}
            </button>
          </li>,
        )}</ol>
        <div className="first-report-hint" role="status">
          <span>{hint}</span>
          <Button size="small" type="primary" disabled={disabled || running}
            onClick={steps[next].action}>{label}</Button>
        </div>
      </>}
    </section>
  );
}
