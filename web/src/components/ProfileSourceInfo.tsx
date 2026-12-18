import { useEffect, useState } from "react";
import { Alert, Button, Modal } from "antd";
import { checkProfileSource, humanError, type SourceCheck } from "../api";

export function sourceLabel(source: SourceCheck, example = false): string {
  if (example) return "方案内置示例数据";
  if (source.engine === "duckdb") {
    return source.dataset?.version
      ? `本地文件 · v${source.dataset.version} · ${source.dataset.rowCount.toLocaleString("zh-CN")} 行`
      : "本地文件 · 等待导入";
  }
  return `Elasticsearch · ${source.index || "索引未配置"}${source.readOnly ? " · 只读连接" : ""}`;
}

export function fetchedAtLabel(value: string | null | undefined): string {
  if (value) {
    const parsed = new Date(value);
    if (Number.isFinite(parsed.getTime())) return parsed.toLocaleString("zh-CN", { hour12: false });
  }
  return "暂无可核实记录";
}

export default function ProfileSourceInfo({ profile, fetchedAt, canvasSource, stale, close, migrate, copyBlank }: {
  profile: string;
  fetchedAt?: string | null;
  canvasSource: string;
  stale: boolean;
  close: () => void;
  migrate: () => void;
  copyBlank?: () => void;
}) {
  const [info, setInfo] = useState<SourceCheck>();
  const [error, setError] = useState("");
  const [check, setCheck] = useState(0);
  useEffect(() => {
    let current = true;
    setInfo(undefined);
    setError("");
    void checkProfileSource(profile).then(result => {
      if (current && result.profile === profile) setInfo(result);
    }).catch(e => { if (current) setError(humanError(e)); });
    return () => { current = false; };
  }, [profile, check]);
  const example = !!info?.reportPeriod.endsWith("内置虚构数据");
  const month = info?.targetMonth;
  return <Modal open title="数据来源与范围" onCancel={close}
    footer={[<Button key="close" onClick={close}>关闭</Button>,
      <Button key="migration" disabled={!info || example} onClick={migrate}>迁移预检</Button>,
      ...(copyBlank && !example && info?.engine === "duckdb" && !info.dataset?.version
        ? [<Button key="copy" onClick={copyBlank}>复制草稿结构并连接索引</Button>] : [])]}>
    {error ? <Alert showIcon type="warning" title="无法核对此方案的数据源" description={error}
      action={<Button size="small" onClick={() => setCheck(n => n + 1)}>重试</Button>} />
      : !info ? <p role="status">正在核对已保存方案…</p>
        : <dl className="run-confirm-list">
          <dt>报告数据源</dt><dd>{sourceLabel(info, example)}</dd>
          <dt>当前范围</dt><dd>{example ? info.reportPeriod : month ? `${month.slice(0,4)}-${month.slice(4)}` : "方案全量范围"}
            {!example && !!info.filterCount && ` · ${info.filterCount} 条已保存行级限制`}</dd>
          <dt>最近成功取数</dt><dd>{fetchedAtLabel(fetchedAt)}{stale && fetchedAt && " · 待更新"}</dd>
          <dt>当前画布</dt><dd>{example ? "显示方案内置示例，不读取外部数据源" : canvasSource}</dd>
        </dl>}
  </Modal>;
}
