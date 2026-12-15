import { useEffect, useRef, useState } from "react";
import { Alert, Input } from "antd";
import { ApiError, humanError } from "../api";
import type { ProfileMeta } from "../types";

type Identity = { name: string; title: string };

function checkName(name: string, taken: boolean) {
  if (!name) return "请填写档案标识。";
  if (!/^[a-z_]/.test(name)) return "请用小写英文字母或下划线开头，中文名称请填在报告标题里。";
  if (!/^[a-z0-9_-]+$/.test(name)) return "只能使用小写英文字母、数字、下划线和连字符。";
  if (name.length < 2 || name.length > 49) return "档案标识应为 2 至 49 个字符。";
  if (taken) return "这个档案标识已被使用，请换一个。原档案不会被覆盖。";
  return "";
}

export function useProfileIdentity(values: Identity, profiles: ProfileMeta[], created?: string | null) {
  const [conflict, setConflict] = useState("");
  const [error, setError] = useState("");
  const name = values.name.trim();
  const title = values.title.trim();
  const taken = name !== created && (name === conflict || profiles.some((p) => p.name.toLowerCase() === name));
  const nameIssue = checkName(name, taken);
  const titleIssue = title ? "" : "请填写报告标题，不能只输入空格。";

  const fail = (e: unknown) => {
    if (e instanceof ApiError && e.status === 409) {
      setConflict(name);
    } else if (e instanceof ApiError && e.status === 404) {
      setError("找不到来源档案，请重新选择要复制的档案。");
    } else if (e instanceof TypeError) {
      setError("未收到创建结果，请恢复连接并确认档案是否已创建后再试。");
    } else {
      const reason = humanError(e);
      setError(/^\d{3}\s/.test(reason) ? "请检查档案内容和服务状态后重试。" : reason);
    }
  };

  return {
    values, name, title, nameIssue, titleIssue, error, fail,
    ready: !nameIssue && !titleIssue,
    conflict: !!name && name === conflict,
    clearError: () => setError(""),
  };
}

export function ProfileIdentityFields({ prefix, identity, disabled, onChange, showErrors = false }: {
  prefix: string;
  identity: ReturnType<typeof useProfileIdentity>;
  disabled: boolean;
  showErrors?: boolean;
  onChange: (patch: Partial<Identity>) => void;
}) {
  const { values, nameIssue, titleIssue, error, conflict } = identity;
  const [titleTouched, setTitleTouched] = useState(false);
  const [nameTouched, setNameTouched] = useState(false);
  const titleError = (showErrors || titleTouched || values.title) && titleIssue;
  const nameError = (showErrors || nameTouched || values.name) && nameIssue;
  const container = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (error || conflict) container.current?.scrollIntoView({ block: "nearest" });
  }, [error, conflict]);

  return (
    <div ref={container} className="profile-identity">
      <label htmlFor={prefix + "-title"}>报告标题（必填）</label>
      <Input id={prefix + "-title"} value={values.title} required disabled={disabled}
        placeholder="例如 云海市图书馆借阅月报" aria-describedby={prefix + "-title-help"}
        status={titleError ? "error" : undefined} aria-invalid={!!titleError}
        onBlur={() => setTitleTouched(true)}
        onChange={(e) => { setTitleTouched(true); onChange({ title: e.target.value }); }} />
      <p id={prefix + "-title-help"} className={titleError ? "add-error" : "identity-hint"} aria-live="polite">
        {titleError || "显示在报告正文和档案列表，可使用中文。"}
      </p>
      <label htmlFor={prefix + "-name"}>档案标识（英文，供系统使用）</label>
      <Input id={prefix + "-name"} value={values.name} required disabled={disabled}
        placeholder="例如 library_monthly" aria-describedby={prefix + "-name-help"}
        status={nameError ? "error" : undefined} aria-invalid={!!nameError}
        onBlur={() => setNameTouched(true)}
        onChange={(e) => { setNameTouched(true); onChange({ name: e.target.value }); }} />
      <p id={prefix + "-name-help"} className={nameError ? "add-error" : "identity-hint"} aria-live="polite">
        {nameError || "2 至 49 个字符，以小写字母或下划线开头，可含数字和连字符。"}
      </p>
      {error && <Alert type="error" showIcon title="创建失败" description={error} />}
    </div>
  );
}
