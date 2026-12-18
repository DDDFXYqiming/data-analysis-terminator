import { useEffect, useState } from "react";
import { Alert, Button, Input, Modal, Radio, Select, Space } from "antd";
import { checkMigration, migrateCandidate, recoverableMigrations, humanError, type MigrationPlan, type MigrationCandidate } from "../api";
import type { ProfileMeta } from "../types";

export default function ProfileMigrationModal({ profile, profiles, close, enabled }: {
  profile: string; profiles: ProfileMeta[]; close: () => void; enabled: (name: string) => void;
}) {
  const [mode, setMode] = useState<"copy" | "bind">("copy");
  const [target, setTarget] = useState<string>();
  const [name, setName] = useState("");
  const [plan, setPlan] = useState<MigrationPlan>();
  const [candidate, setCandidate] = useState<MigrationCandidate>();
  const [pending, setPending] = useState<"plan" | "prepare" | "activate" | "discard">();
  const [error, setError] = useState("");
  const [interrupted, setInterrupted] = useState<Awaited<ReturnType<typeof recoverableMigrations>>>([]);
  const [recovering, setRecovering] = useState<string>();
  const token = plan?.token;
  const running = pending === "prepare" || candidate?.status === "running";
  useEffect(() => {
    if (!running || !token) return;
    let current = true;
    const timer = window.setInterval(() => {
      void migrateCandidate(profile, "status", token).then(value => {
        if (current && value.status === "running") setCandidate(value);
      }).catch(() => {});
    }, 1200);
    return () => { current = false; window.clearInterval(timer); };
  }, [profile, running, token]);
  useEffect(() => {
    let current = true;
    void recoverableMigrations(profile).then(rows => {
      if (current) setInterrupted(rows);
    }).catch(e => { if (current) setError(humanError(e)); });
    return () => { current = false; };
  }, [profile]);
  const recover = async (token: string) => {
    setRecovering(token);
    setError("");
    try {
      const receipt = await migrateCandidate(profile, "discard", token);
      if (receipt.status === "cancelled" || receipt.status === "enabled") {
        setInterrupted(rows => rows.filter(row => row.token !== token));
        if (receipt.status === "enabled") setError("该候选已经启用，未删除任何数据；可从方案列表打开。");
      }
    } catch (e) { setError(humanError(e)); }
    finally { setRecovering(undefined); }
  };
  const ready = candidate?.status === "ready";
  const clear = () => { setPlan(undefined); setCandidate(undefined); setError(""); };
  const check = async () => {
    clear();
    setPending("plan");
    try { setPlan(await checkMigration(profile, mode, target)); }
    catch (e) { setError(humanError(e)); }
    finally { setPending(undefined); }
  };
  const action = async (step: "prepare" | "activate" | "discard") => {
    if (!token) return;
    setPending(step);
    setError("");
    try {
      const value = await migrateCandidate(profile, step, token, step === "prepare" ? name : undefined);
      setCandidate(value);
      if (value.status === "enabled" && value.candidate) enabled(value.candidate);
    } catch (e) { setError(humanError(e)); }
    finally { setPending(current => current === step ? undefined : current); }
  };
  return <Modal open title="迁移方案的数据来源" onCancel={close} maskClosable={!pending && !ready}
    closable={!pending && !ready} keyboard={!pending && !ready}
    footer={[
      <Button key="close" disabled={!!pending || ready} onClick={close}>返回原方案</Button>,
      (running || ready) && <Button key="discard" disabled={pending === "discard" || pending === "activate"}
        onClick={() => void action("discard")}>{running ? "取消候选" : "丢弃候选"}</Button>,
      ready ? <Button key="activate" type="primary" disabled={!!pending} onClick={() => void action("activate")}>确认启用新方案</Button>
        : token && !candidate && !running
          ? <Button key="prepare" disabled={!!pending || name.trim().length < 2} type="primary" onClick={() => void action("prepare")}>确认创建独立候选</Button>
          : <Button key="check" type="primary" loading={pending === "plan"} disabled={!!pending || running || mode === "bind" && !target}
              onClick={() => void check()}>核对迁移条件</Button>,
    ]}>
    <Space orientation="vertical" style={{ width: "100%" }}>
      <p>预检不会写数据。原方案、数据和历史成品保留不动，成功启用后也能切回。</p>
      <Radio.Group value={mode} disabled={!!pending || ready || running} onChange={e => { setMode(e.target.value); clear(); }}>
        <Radio.Button value="copy">复制范围内数据</Radio.Button>
        <Radio.Button value="bind">改用已有来源，不复制</Radio.Button>
      </Radio.Group>
      {mode === "bind" && <Select aria-label="已有目标方案" showSearch={{ optionFilterProp: "label" }} placeholder="选择已用另一来源的方案" style={{ width: "100%" }}
        options={profiles.filter(row => row.name !== profile).map(row => ({ value: row.name, label: row.description ? row.description + " · " + row.name : row.name }))}
        disabled={!!pending || ready || running} value={target} onChange={value => { setTarget(value); clear(); }} />}
      {interrupted.map(row => <Alert key={row.token} showIcon type="warning"
        title={`上次迁移留下候选：${row.candidate}`}
        description="仅在确认属于这次迁移且未启用时清理；然后可以重新预检。"
        action={<Button loading={recovering === row.token} disabled={!!pending || !!recovering || ready}
          onClick={() => void recover(row.token)}>核对并清理</Button>} />)}
      {error && <Alert type="error" showIcon title={error} />}
      {plan && <>
        <p>{plan.data || "来源未核实"} → {plan.targetEngine === "duckdb" ? "独立本地数据" : "Elasticsearch"}</p>
        {plan.mode === "copy" && plan.targetEngine === "elasticsearch" &&
          <Alert type="warning" showIcon title="确认后会写入部署专门允许的新索引。不会向原索引或已有索引写入。" />}
        <ul>{plan.findings.map((item, i) => <li key={`${item.key}:${i}`}>
          {item.status === "blocked" ? "未通过：" : item.status === "review" ? "需确认：" : ""}{item.text}
        </li>)}</ul>
      </>}
      {token && !candidate && !running && <Input aria-label="新方案名称" placeholder="新方案名称" value={name} maxLength={49}
        onChange={e => setName(e.target.value)} />}
      {running && <p role="status">正在核对数据、指标、报告正文和台账…</p>}
      {candidate?.error && <Alert type="error" showIcon title={candidate.error} />}
      {candidate?.status === "cancelled" && <p role="status">已取消，原方案没变。</p>}
      {ready && <Alert type="success" showIcon title="候选已通过核对，尚未启用"
        description={`候选：${candidate.candidate} · ${String(candidate.summary.rows ?? "—")} 行 · ${String(candidate.summary.metrics ?? "—")} 项指标 · ${String(candidate.summary.verifiedOutputs ?? "—")} 份正文或台账一致；保留原方案供切回。`} />}
    </Space>
  </Modal>;
}
