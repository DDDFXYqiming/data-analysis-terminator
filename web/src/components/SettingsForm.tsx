import AppearanceSettings from "./AppearanceSettings";
import { useEffect, useMemo, useRef, useState } from "react";
import { Alert, Button, Input, InputNumber, Select, Spin, Switch, message } from "antd";
import { fetchSettings, humanError, saveSettings, testConnection, type ConnectionTestResult } from "../api";
import { HintIcon } from "./HintIcon";
import "./SettingsForm.css";
import type { SettingsPayload } from "../types";
import { SETTINGS_SAVED_EVENT } from "../chat/chatImages";

type FieldVal = string | number | boolean | undefined;

const BOOL_KEYS = new Set(["ES_VERIFY_CERTS", "UPLOAD_REPORT_ENABLED", "LLM_CHAT_IMAGES"]);
const MODEL_IDENTITY_KEYS = new Set(["LLM_BASE_URL", "LLM_MODEL", "LLM_PROTOCOL"]);

const SELECT_KEYS: Record<string, { value: string; label: string; hint?: string }[]> = {
  LLM_REASONING_EFFORT: [
    { value: "", label: "使用默认档位", hint: "由模型服务决定。若需关闭，请明确选择关闭思考。" },
    { value: "off", label: "关闭思考（off）", hint: "报告和 AI 对话都会请求关闭思考，实际效果取决于模型。" },
    { value: "minimal", label: "最低（minimal）" },
    { value: "low", label: "低（low）" },
    { value: "medium", label: "中（medium）" },
    { value: "high", label: "高（high）" },
    { value: "xhigh", label: "更高（xhigh）" },
    { value: "max", label: "最高（max）" },
  ],
  LLM_AUTH_TYPE: [
    { value: "bearer", label: "标准鉴权", hint: "根据接口协议使用 Bearer 或 x-api-key。" },
    { value: "x-server-param", label: "X-Server-Param", hint: "仅在网关要求时使用。" },
  ],
  LLM_PROTOCOL: [
    {
      value: "openai-chat",
      label: "OpenAI Chat Completions",
      hint: "base_url 形如 https://api.openai.com/v1，key 用 Bearer",
    },
    {
      value: "openai-responses",
      label: "OpenAI Responses",
      hint: "base_url 同上，走 /responses",
    },
    {
      value: "anthropic-messages",
      label: "Anthropic Messages",
      hint: "base_url 形如 https://api.anthropic.com/v1，key 用 x-api-key",
    },
  ],
};
const NUM_KEYS = new Set([
  "LLM_TIMEOUT_SECONDS",
  "LLM_CONTEXT_WINDOW",
  "IMPORT_BATCH_SIZE",
]);

const FIELD_META: Record<string, { label: string; hint: string; advanced?: boolean }> = {
  ES_URL: { label: "数据源地址", hint: "Elasticsearch 的地址，如 http://127.0.0.1:9200" },
  ES_INDEX: { label: "默认索引", hint: "数据所在的索引名，如 sample_orders" },
  ES_VERIFY_CERTS: { label: "校验 HTTPS 证书", hint: "默认校验；内网自签证书时可关闭" },
  LLM_PROTOCOL: { label: "接口协议", hint: "模型服务走哪种协议，默认 OpenAI Chat" },
  LLM_BASE_URL: { label: "模型地址", hint: "如 https://api.deepseek.com/v1（到 /v1 为止）" },
  LLM_MODEL: { label: "模型名", hint: "按服务商提供的原名填写，可保留斜杠" },
  LLM_CHAT_IMAGES: { label: "对话支持图片输入", hint: "仅在服务商确认当前模型支持看图时开启。换模型、地址或接口后默认关闭；图片只在你发送时交给当前模型。" },
  LLM_API_KEY: { label: "API 密钥", hint: "服务商给的 API Key" },
  LLM_AUTH_TYPE: { label: "鉴权方式", hint: "默认 bearer；特殊网关用 x-server-param", advanced: true },
  LLM_CONTEXT_WINDOW: { label: "对话上下文上限", hint: "按模型服务商的实际 token 上限填写（8,192–2,000,000），供 Pi 判定何时压缩，不改变报告设置。", advanced: true },
  LLM_TIMEOUT_SECONDS: { label: "超时（秒）", hint: "单次请求最长等待时间，默认 120", advanced: true },
  LLM_REASONING_EFFORT: { label: "思考档位", hint: "适用于报告和 AI 对话，具体档位取决于模型支持情况。" },
  IMPORT_BATCH_SIZE: { label: "导入批量大小", hint: "每批写入多少条文档", advanced: true },
  OUTPUTS_DIR: { label: "输出目录", hint: "报告产物落盘位置，默认 outputs" },
  LOGS_DIR: { label: "日志目录", hint: "日志文件位置，默认 logs" },
  UPLOAD_REPORT_ENABLED: { label: "启用报告上传", hint: "是否把报告推送到 SFTP，默认关" },
  SFTP_UPLOAD_DIR: { label: "上传目录", hint: "SFTP 上的目标目录，如 /incoming/reports", advanced: true },
};

const advancedNames: Record<string, string> = {
  llm: "鉴权与超时",
  io: "导入批量",
  upload: "报告上传与目录",
};

function asBool(v: FieldVal): boolean {
  if (typeof v === "boolean") return v;
  return String(v ?? "").toLowerCase() === "true";
}

export default function SettingsForm({modelOnly = false}: {modelOnly?: boolean}) {
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [payload, setPayload] = useState<SettingsPayload | null>(null);
  const [draft, setDraft] = useState<Record<string, FieldVal>>({});
  const [testing, setTesting] = useState<"" | ConnectionTestResult["kind"]>("");
  const [testResult, setTestResult] = useState<ConnectionTestResult | null>(null);
  const [advancedOpen, setAdvancedOpen] = useState<Record<string, boolean>>({});

  const testVersion = useRef(0);
  const invalidateTest = () => {
    testVersion.current++;
    setTestResult(null);
    setTesting("");
  };
  const change = (key: string, value: FieldVal) => {
    invalidateTest();
    setDraft(prev => ({
      ...prev, [key]: value,
      ...(MODEL_IDENTITY_KEYS.has(key) && prev[key] !== value ? { LLM_CHAT_IMAGES: false } : {}),
    }));
  };

  const readVersion = useRef(0);
  const load = async () => {
    const version = ++readVersion.current;
    setLoading(true);
    setError(null);
    invalidateTest();
    try {
      const data = await fetchSettings();
      if (version !== readVersion.current) return;
      setPayload(data);
      const init: Record<string, FieldVal> = {};
      for (const [k, v] of Object.entries(data.settings)) {
        init[k] = k === "LLM_CHAT_IMAGES" && data.effective?.LLM_CHAT_IMAGES !== undefined
          ? !!data.effective.LLM_CHAT_IMAGES : v.masked ? "" : v.value ?? "";
      }
      setDraft(init);
    } catch (e: any) {
      if (version === readVersion.current) setError(e.message || String(e));
    } finally {
      if (version === readVersion.current) setLoading(false);
    }
  };

  useEffect(() => {
    load();
    return () => { readVersion.current++; testVersion.current++; };
  }, []);

  const dirtyKeys = useMemo(() => {
    if (!payload) return [];
    const out: string[] = [];
    for (const [k, v] of Object.entries(payload.settings)) {
      if (v.masked) {
        if (String(draft[k] ?? "").length > 0) out.push(k);
      } else if (k === "LLM_CHAT_IMAGES") {
        if (asBool(draft[k]) !== (payload.effective?.LLM_CHAT_IMAGES ?? asBool(v.value ?? ""))) out.push(k);
      } else {
        if (String(draft[k] ?? "") !== String(v.value ?? "")) out.push(k);
      }
    }
    return out;
  }, [payload, draft]);

  const runTest = async (kind: ConnectionTestResult["kind"]) => {
    const version = ++testVersion.current;
    setTesting(kind);
    setTestResult(null);
    const overrides: Record<string, string> = {};
    for (const key of dirtyKeys) {
      if (key.startsWith(kind === "es" ? "ES_" : "LLM_")) overrides[key] = String(draft[key] ?? "");
    }
    try {
      const result = await testConnection(kind, overrides);
      if (version === testVersion.current) setTestResult(result);
    } catch (e) {
      if (version === testVersion.current) setTestResult({ ok: false, kind, message: humanError(e) });
    } finally {
      if (version === testVersion.current) setTesting("");
    }
  };

  const validation: Record<string, string> = {};
  for (const key of NUM_KEYS) {
    const raw = draft[key];
    if (raw === undefined || raw === "") continue;
    const min = key.endsWith("RETRIES") ? 0 : 1;
    if (!Number.isInteger(Number(raw)) || Number(raw) < min) {
      validation[key] = `请输入不小于 ${min} 的整数`;
    }
  }
  const invalid = dirtyKeys.some(key => validation[key]);

  const handleSave = async () => {
    if (!payload || !dirtyKeys.length || invalid) return;
    setSaving(true);
    try {
      const settings: Record<string, unknown> = {};
      for (const k of dirtyKeys) {
        const raw = draft[k];
        if (payload.settings[k]?.masked && String(raw ?? "").length === 0) continue;
        settings[k] = BOOL_KEYS.has(k) ? asBool(raw) : raw;
      }
      if (Object.keys(settings).length === 0) {
        message.info("没有需要写入的改动");
        return;
      }
      if (dirtyKeys.some(k => MODEL_IDENTITY_KEYS.has(k))) settings.LLM_CHAT_IMAGES = asBool(draft.LLM_CHAT_IMAGES);
      const res = await saveSettings(settings);
      window.dispatchEvent(new Event(SETTINGS_SAVED_EVENT));
      const changes = Object.keys(settings);
      const notices = [`已写入 ${res.written} 项并重载当前 API 配置。`];
      if (changes.some(k => k.startsWith("LLM_"))) {
        notices.push("新报告和下一轮 AI 对话将使用这组设置。");
      }
      if (changes.includes("LOGS_DIR")) notices.push("日志目录需重启服务后使用。");
      message.success(notices.join(""), 6);
      await load();
    } catch (e: any) {
      message.error(`保存失败：${humanError(e)}`);
    } finally {
      setSaving(false);
    }
  };

  if (loading) {
    return (
      <div style={{ textAlign: "center", padding: "60px 0" }}>
        <Spin description="读取配置中…" />
      </div>
    );
  }

  if (error) {
    return (
      <>
        {!modelOnly && <AppearanceSettings />}
        <Alert
          type="error"
          showIcon
          message="无法读取配置"
          description={error}
          action={<Button size="small" onClick={load}>重试</Button>}
        />
      </>
    );
  }

  if (!payload) return null;

  const renderRow = (k: string) => {
    const meta = payload.settings[k] ?? {
      masked: false,
      filled: false,
      value: "",
    };
    const inheritedKey = k === "LLM_API_KEY" && !meta.filled && !!payload.effective?.LLM_API_KEY;
    const inheritedValue = k === "LLM_MODEL" || k === "LLM_BASE_URL" ? payload.effective?.[k] : null;
    const val = draft[k];
    const changed = dirtyKeys.includes(k);
    const fm = FIELD_META[k];
    const label = fm?.label ?? k;
    return (
      <div className="settings-row" key={k}>
        <div className="settings-key">
          <span className="settings-label">{label}</span>
          <code className="settings-env-key" title="选中后可复制变量名" tabIndex={0}
            onFocus={e => window.getSelection()?.selectAllChildren(e.currentTarget)}>{k}</code>
          {changed && (
            <span className="settings-dirty" title="有未保存的修改">
              ●
            </span>
          )}
          {fm?.hint && (
            <HintIcon text={fm.hint} placement="right" />
          )}
        </div>
        <div className="settings-control">
          {SELECT_KEYS[k] ? (
            <div>
              <Select
                aria-label={fm?.label ?? k}
                value={String(val || SELECT_KEYS[k][0].value)}
                onChange={(v) => change(k, v)}
                style={{ width: "100%", maxWidth: 300 }}
                options={SELECT_KEYS[k].map((o) => ({
                  value: o.value,
                  label: o.label,
                }))}
              />
              <div className="settings-hint">
                {SELECT_KEYS[k].find((o) => o.value === String(val || SELECT_KEYS[k][0].value))?.hint}
              </div>
            </div>
          ) : BOOL_KEYS.has(k) ? (
            <Switch aria-label={label}
              checked={k === "ES_VERIFY_CERTS" && val === "" ? payload.effective?.ES_VERIFY_CERTS !== false : asBool(val)}
              onChange={(c) => change(k, c)}
            />
          ) : NUM_KEYS.has(k) ? (
            <InputNumber aria-label={label} placeholder={fm?.hint}
              status={validation[k] ? "error" : undefined} aria-invalid={!!validation[k]}
              aria-describedby={validation[k] ? `setting-error-${k}` : undefined}
              value={val === "" || val === undefined ? undefined : Number(val)}
              onChange={(n) => change(k, n ?? "")}
              style={{ width: "100%" }}
            />
          ) : (
            <Input
              aria-label={label}
              status={validation[k] ? "error" : undefined} aria-invalid={!!validation[k]}
              aria-describedby={validation[k] ? `setting-error-${k}` : undefined}
              type={meta.masked ? "password" : "text"}
              value={String(val ?? "")}
              placeholder={
                meta.masked
                  ? meta.filled || inheritedKey
                    ? `${meta.preview || "已设置"} — 留空保持不变`
                    : "未设置"
                  : inheritedValue || fm?.hint || ""
              }
              onChange={(e) => change(k, e.target.value)}
            />
          )}
          {validation[k] && <div className="settings-inline-error" id={`setting-error-${k}`} role="alert">{validation[k]}</div>}
          {meta.masked && (meta.filled || inheritedKey) && (
            <div className="settings-masked-note">{inheritedKey ? "已从运行环境读取，留空不改" : "已配置，留空不改"}</div>
          )}
        </div>
      </div>
    );
  };

  const groups = payload.groups.filter(g => modelOnly ? g.key === "llm" : g.key !== "upload");
  const advancedSection = (key: string) => {
    const fields = payload.groups.find(g => g.key === key)?.fields ?? [];
    const extra = fields.filter(k => FIELD_META[k]?.advanced || key === "upload");
    if (!extra.length) return null;
    const open = !!advancedOpen[key];
    const errors = extra.filter(k => validation[k]).length;
    const changes = extra.filter(k => dirtyKeys.includes(k)).length;
    const configured = extra.filter(k => payload.settings[k]?.filled).length;
    return <div key={key}>
      <button type="button" className="settings-advanced-toggle" aria-expanded={open}
        onClick={() => setAdvancedOpen(prev => ({ ...prev, [key]: !open }))}>
        {open ? "▾" : "▸"} {advancedNames[key] ?? "其他设置"}
        {errors > 0 && <span className="settings-inline-error"> · {errors} 项需修正</span>}
        {changes > 0 ? ` · ${changes} 项未保存` : configured > 0 ? ` · 已配置 ${configured} 项` : " · 使用默认值"}
      </button>
      {open && extra.map(renderRow)}
    </div>;
  };

  return (
    <div className="settings-form">
      {!modelOnly && <AppearanceSettings />}
      <div className="settings-hint">以下配置需点击保存。已配置的密钥留空保持不变。</div>
      {groups.map((g) => {
        const basic = g.fields.filter((k) => !FIELD_META[k]?.advanced);
        return (
        <div className="settings-group" key={g.key}>
          <div className="settings-group-label">{g.label}</div>
          {g.key === "es" && payload.effective && (() => {
            const eff = payload.effective as Record<string, unknown>;
            const url = String(eff.ES_URL ?? "").trim();
            const idx = String(eff.ES_INDEX ?? "").trim();
            const verify = eff.ES_VERIFY_CERTS;
            if (!url && !idx) return null;
            return (
              <div className="settings-effective" role="status">
                <span className="settings-effective-tag">当前生效</span>
                <code>{url || "（未设置）"}</code>
                {idx && <code>{idx}</code>}
                {verify === false && <span className="settings-effective-note">不校验 HTTPS 证书</span>}
              </div>
            );
          })()}
          {g.key === "llm" && <>
            <p className="settings-model-note">报告生成和 AI 对话共用以下设置。对话需要模型支持流式输出和工具调用。</p>
            {!!payload.effective?.LLM_MODEL && !!payload.effective.LLM_BASE_URL && (
              <div className="settings-effective" role="status">
                <span className="settings-effective-tag">当前生效</span>
                <code>{String(payload.effective.LLM_MODEL)}</code>
                <code>{String(payload.effective.LLM_BASE_URL)}</code>
                <span>{payload.effective.LLM_API_KEY ? "密钥已配置" : "密钥未配置"}</span>
              </div>
            )}
          </>}
          {basic.map(renderRow)}
          {advancedSection(g.key)}
          {g.key === "io" && advancedSection("upload")}
          {(g.key === "es" || g.key === "llm") && (
            <div className="settings-test-row">
              <Button
                size="small"
                type="default"
                loading={testing === (g.key === "es" ? "es" : "model")}
                disabled={saving || !!testing}
                title={g.key === "llm" ? "分别测试报告请求和带工具定义的流式对话，不保存设置" : undefined}
                onClick={() => runTest(g.key === "es" ? "es" : "model")}
              >
                {g.key === "es" ? "测试 ES 连接" : "测试报告与对话"}
              </Button>
              {g.key === "llm" && <Button size="small" loading={testing === "models"} disabled={saving || !!testing}
                onClick={() => runTest("models")}>查看可用模型</Button>}
              {testResult && (g.key === "es" ? testResult.kind === "es" : testResult.kind !== "es") && (
                <span
                  role="status"
                  className={"settings-test-result " + (testResult.ok ? "ok" : "bad")}
                >
                  {testResult.ok ? "✓ " : "✗ "}
                  {testResult.message}
                  {testResult.latency_ms != null ? `（${testResult.latency_ms}ms）` : ""}
                </span>
              )}
            </div>
          )}
          {g.key === "llm" && !!testResult?.models?.length && (
            <div className="settings-model-list" aria-label="当前服务提供的模型">
              {testResult.models.map(name => (
                <Button key={name} size="small" type="text" title={name} onClick={() => change("LLM_MODEL", name)}>{name}</Button>
              ))}
            </div>
          )}
        </div>
        );
      })}
      <div className="settings-actions">
        <Button onClick={load} disabled={saving}>
          重新读取
        </Button>
        {invalid && <span className="settings-inline-error" role="alert">请先修正标记的设置</span>}
        <Button
          type="primary"
          onClick={handleSave}
          loading={saving}
          disabled={dirtyKeys.length === 0 || invalid || !!testing}
        >
          保存{dirtyKeys.length > 0 ? `（${dirtyKeys.length} 项）` : ""}
        </Button>
      </div>
    </div>
  );
}
