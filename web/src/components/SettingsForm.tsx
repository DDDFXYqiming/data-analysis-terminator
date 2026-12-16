import { useEffect, useMemo, useRef, useState } from "react";
import { Alert, Button, Input, InputNumber, Select, Spin, Switch, message } from "antd";
import { fetchSettings, saveSettings, testConnection, type ConnectionTestResult } from "../api";
import { HintIcon } from "./HintIcon";
import "./SettingsForm.css";
import type { SettingsPayload } from "../types";

type FieldVal = string | number | boolean | undefined;

const BOOL_KEYS = new Set(["ES_VERIFY_CERTS", "LLM_REPORT_ENABLED", "UPLOAD_REPORT_ENABLED"]);

/**
 * 取值有限的字段，用下拉而不是让用户手打。
 *
 * 手打协议名最容易出的错是拼错一个字母 —— 后端会按默认协议兜底，
 * 于是「我明明选了 Anthropic」和「请求打到 /chat/completions」同时成立，
 * 而界面上没有任何地方会显示这件事。
 *
 * `hint` 跟着选项走：协议决定了 base_url 该填什么、key 怎么带，
 * 这两件事不该让用户自己去猜。
 */
const SELECT_KEYS: Record<string, { value: string; label: string; hint?: string }[]> = {
  LLM_REASONING_EFFORT: [
    { value: "", label: "使用默认档位", hint: "跟随对话服务或模型设置，留空不等于关闭。" },
    { value: "off", label: "关闭思考（off）", hint: "从下一轮对话生效。实际档位取决于模型支持情况。" },
    { value: "minimal", label: "最低（minimal）" },
    { value: "low", label: "低（low）" },
    { value: "medium", label: "中（medium）" },
    { value: "high", label: "高（high）" },
    { value: "xhigh", label: "更高（xhigh）" },
    { value: "max", label: "最高（max）" },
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
      hint: "base_url 同上，走 /responses；不支持流式",
    },
    {
      value: "anthropic-messages",
      label: "Anthropic Messages",
      hint: "base_url 形如 https://api.anthropic.com/v1，key 用 x-api-key；不支持流式",
    },
  ],
};
const NUM_KEYS = new Set([
  "LLM_TIMEOUT_SECONDS",
  "LLM_MAX_RETRIES",
  "LLM_REPORT_TIMEOUT_SECONDS",
  "LLM_REPORT_MAX_RETRIES",
  "LLM_REPORT_MAX_TOKENS",
  "IMPORT_BATCH_SIZE",
]);

/**
 * #56：设置项的中文名 + 一句「填什么」+ 是否高级项。
 *
 * 标签不再直接裸露环境变量名（ES_URL、LLM_PROTOCOL 这种），
 * 而是中文名为主、原变量名缩成旁边的小字，让不懂开发的人也能看懂。
 * advanced=true 的项默认折叠，点开才显示。
 */
const FIELD_META: Record<string, { label: string; hint: string; advanced?: boolean }> = {
  ES_URL: { label: "数据源地址", hint: "Elasticsearch 的地址，如 http://127.0.0.1:9200" },
  ES_INDEX: { label: "默认索引", hint: "数据所在的索引名，如 sample_orders" },
  ES_VERIFY_CERTS: { label: "校验 HTTPS 证书", hint: "默认校验；内网自签证书时可关闭" },
  LLM_PROTOCOL: { label: "接口协议", hint: "模型服务走哪种协议，默认 OpenAI Chat" },
  LLM_BASE_URL: { label: "报告模型地址", hint: "如 https://api.deepseek.com/v1（到 /v1 为止）" },
  LLM_MODEL: { label: "报告模型名", hint: "如 deepseek-chat" },
  PI_CHAT_MODEL: { label: "Pi 对话模型", hint: "填写 Pi 已注册的模型标识，保留服务商前缀" },
  LLM_API_KEY: { label: "API 密钥", hint: "服务商给的 API Key" },
  LLM_AUTH_TYPE: { label: "鉴权方式", hint: "默认 bearer；特殊网关用 x-server-param", advanced: true },
  LLM_TIMEOUT_SECONDS: { label: "超时（秒）", hint: "单次请求最长等待时间，默认 120", advanced: true },
  LLM_MAX_RETRIES: { label: "重试次数", hint: "请求失败后重试的次数", advanced: true },
  LLM_REASONING_EFFORT: { label: "思考档位", hint: "保存后从下一轮对话生效，支持的档位因模型而异。可在回复下方查看 Pi 使用的档位。" },
  LLM_REPORT_ENABLED: { label: "启用报告模型", hint: "是否为报告单独配一套模型，默认关", advanced: true },
  LLM_REPORT_TIMEOUT_SECONDS: { label: "报告超时（秒）", hint: "报告生成时的单次请求超时", advanced: true },
  LLM_REPORT_MAX_RETRIES: { label: "报告重试次数", hint: "报告生成失败后的重试次数", advanced: true },
  LLM_REPORT_MAX_TOKENS: { label: "报告最大输出", hint: "报告模型单次最多输出的 token 数", advanced: true },
  IMPORT_BATCH_SIZE: { label: "导入批量大小", hint: "每批写入多少条文档", advanced: true },
  OUTPUTS_DIR: { label: "输出目录", hint: "报告产物落盘位置，默认 outputs" },
  LOGS_DIR: { label: "日志目录", hint: "日志文件位置，默认 logs" },
  UPLOAD_REPORT_ENABLED: { label: "启用报告上传", hint: "是否把报告推送到 SFTP，默认关" },
  SFTP_UPLOAD_DIR: { label: "上传目录", hint: "SFTP 上的目标目录，如 /incoming/reports", advanced: true },
};

const advancedNames: Record<string, string> = {
  llm: "鉴权、超时与重试",
  llm_report: "报告生成与输出限制",
  io: "导入批量",
  upload: "报告上传与目录",
};

function asBool(v: FieldVal): boolean {
  if (typeof v === "boolean") return v;
  return String(v ?? "").toLowerCase() === "true";
}

export default function SettingsForm() {
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [payload, setPayload] = useState<SettingsPayload | null>(null);
  const [draft, setDraft] = useState<Record<string, FieldVal>>({});
  const [testing, setTesting] = useState<"" | "es" | "model">("");
  const [testResult, setTestResult] = useState<ConnectionTestResult | null>(null);
  // #56：高级项默认折叠，按组记录是否展开
  const [advancedOpen, setAdvancedOpen] = useState<Record<string, boolean>>({});

  const runTest = async (kind: "es" | "model") => {
    setTesting(kind);
    setTestResult(null);
    const overrides: Record<string, string> = {};
    for (const [key, val] of Object.entries(draft)) {
      const text = String(val ?? "").trim();
      if (text) overrides[key] = text;
    }
    try {
      setTestResult(await testConnection(kind, overrides));
    } catch (e) {
      setTestResult({ ok: false, kind, message: e instanceof Error ? e.message : String(e) });
    } finally {
      setTesting("");
    }
  };

  const readVersion = useRef(0);
  const load = async () => {
    const version = ++readVersion.current;
    setLoading(true);
    setError(null);
    setTestResult(null);
    try {
      const data = await fetchSettings();
      if (version !== readVersion.current) return;
      setPayload(data);
      const init: Record<string, FieldVal> = {};
      for (const [k, v] of Object.entries(data.settings)) {
        // masked 项不预填：显示空，代表「保持原值不变」
        init[k] = v.masked ? "" : v.value ?? "";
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
    return () => { readVersion.current++; };
  }, []);

  const dirtyKeys = useMemo(() => {
    if (!payload) return [];
    const out: string[] = [];
    for (const [k, v] of Object.entries(payload.settings)) {
      if (v.masked) {
        // 敏感项：只有用户真的输入了才算改动
        if (String(draft[k] ?? "").length > 0) out.push(k);
      } else {
        if (String(draft[k] ?? "") !== String(v.value ?? "")) out.push(k);
      }
    }
    return out;
  }, [payload, draft]);

  const validation: Record<string, string> = {};
  const piModel = String(draft.PI_CHAT_MODEL ?? "").trim();
  if (piModel && !/^[^/\s]+\/[^/\s].*/.test(piModel)) {
    validation.PI_CHAT_MODEL = "请填写服务商/模型ID，例如 local/monthly。";
  }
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
        // 敏感项留空 = 不修改，绝不回传空串把密钥清掉
        if (payload.settings[k]?.masked && String(raw ?? "").length === 0) continue;
        settings[k] = BOOL_KEYS.has(k) ? asBool(raw) : raw;
      }
      if (Object.keys(settings).length === 0) {
        message.info("没有需要写入的改动");
        return;
      }
      const res = await saveSettings(settings);
      const changes = Object.keys(settings);
      const notices = [`已写入 ${res.written} 项并重载当前 API 配置。`];
      if (changes.some(k => ["LLM_MODEL", "PI_CHAT_MODEL", "LLM_REASONING_EFFORT"].includes(k))) {
        notices.push("现有回复不中断，下轮对话读取新配置。");
      }
      if (changes.includes("LOGS_DIR")) notices.push("日志目录需重启服务后使用。");
      notices.push("其他已启动的服务需分别重载。");
      message.success(notices.join(""), 6);
      await load();
    } catch (e: any) {
      message.error(`保存失败：${e.message}`);
    } finally {
      setSaving(false);
    }
  };

  if (loading) {
    return (
      <div style={{ textAlign: "center", padding: "60px 0" }}>
        <Spin tip="读取配置中…" />
      </div>
    );
  }

  if (error) {
    return (
      <Alert
        type="error"
        showIcon
        message="无法读取配置"
        description={error}
        action={
          <Button size="small" onClick={load}>
            重试
          </Button>
        }
      />
    );
  }

  if (!payload) return null;

  const renderRow = (k: string) => {
    const meta = payload.settings[k] ?? {
      masked: false,
      filled: false,
      value: "",
    };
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
                onChange={(v) => setDraft((p) => ({ ...p, [k]: v }))}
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
              onChange={(c) => setDraft((p) => ({ ...p, [k]: c }))}
            />
          ) : NUM_KEYS.has(k) ? (
            <InputNumber aria-label={label} placeholder={fm?.hint}
              status={validation[k] ? "error" : undefined} aria-invalid={!!validation[k]}
              aria-describedby={validation[k] ? `setting-error-${k}` : undefined}
              value={val === "" || val === undefined ? undefined : Number(val)}
              onChange={(n) => setDraft((p) => ({ ...p, [k]: n ?? "" }))}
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
                  ? meta.filled
                    ? `${meta.preview || "已设置"} — 留空保持不变`
                    : "未设置"
                  : fm?.hint ?? ""
              }
              onChange={(e) => setDraft((p) => ({ ...p, [k]: e.target.value }))}
            />
          )}
          {validation[k] && <div className="settings-inline-error" id={`setting-error-${k}`} role="alert">{validation[k]}</div>}
          {k === "PI_CHAT_MODEL" && <>
            <div className="settings-hint">
              {String(val ?? "").trim()
                ? "右栏对话使用 Pi 中的此模型，找不到时停止。报告地址和密钥不会传给 Pi。"
                : String(draft.LLM_BASE_URL ?? "").trim()
                  ? "已设置报告模型地址。右栏对话需另填 Pi 模型，未填写时不会发送消息。"
                  : String(draft.LLM_MODEL ?? "").trim()
                    ? `将从 Pi 查找 ${draft.LLM_MODEL}，找不到时停止。`
                    : "留空使用 Pi 对话服务默认模型。"}
            </div>
            <details className="settings-pi-guide">
              <summary>如何让右栏使用私有模型？</summary>
              <p>右栏只识别 Pi 已注册的模型。要共用同一服务，在运行 Pi 的机器上打开
                <code> ~/.pi/agent/models.json </code>（自定义目录以 <code>PI_CODING_AGENT_DIR</code> 为准）。</p>
              <p>在 <code>providers</code> 下为该服务设置 <code>baseUrl</code>、接口类型和模型 ID，
                在 Pi 侧独立配置凭据。重启 Pi 对话服务，在上方填写完整标识，例如 <code>local/monthly</code>。</p>
              <p>「测试报告模型连接」仅测试报告。保存后，请在右栏发送一条消息核对实际模型。</p>
            </details>
          </>}
          {/* #57：敏感项「已配置，留空不改」常驻显示，不只藏在占位符和「?」里 */}
          {meta.masked && meta.filled && (
            <div className="settings-masked-note">已配置，留空不改</div>
          )}
        </div>
      </div>
    );
  };

  const groups = payload.groups.filter(g => g.key !== "llm_report" && g.key !== "upload");
  const advancedSection = (key: string) => {
    const fields = payload.groups.find(g => g.key === key)?.fields ?? [];
    const extra = fields.filter(k => FIELD_META[k]?.advanced || key === "upload" || key === "llm_report");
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
    <div className="settings-form" onChange={() => setTestResult(null)}>
      <div className="settings-hint">各项可按需填写。留空沿用环境或默认值，密钥留空保持不变。</div>
      {groups.map((g) => {
        const basic = g.fields.filter((k) => !FIELD_META[k]?.advanced);
        return (
        <div className="settings-group" key={g.key}>
          <div className="settings-group-label">{g.label}</div>
          {/* #65：.env 可以是空的（靠进程环境变量提供），输入框全空会被误以为没配。
              把当前进程真正在用的值摆出来。 */}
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
          {g.key === "llm" && <p className="settings-model-note">报告按下方连接生成。AI 对话单独从 Pi 选模，使用 Pi 自己的凭据。</p>}
          {basic.map(renderRow)}
          {advancedSection(g.key)}
          {g.key === "llm" && advancedSection("llm_report")}
          {g.key === "io" && advancedSection("upload")}
          {/* #83：测试按钮放进对应配置区块底部，改完即可就地测试 */}
          {(g.key === "es" || g.key === "llm") && (
            <div className="settings-test-row">
              <Button
                size="small"
                type="default"
                loading={testing === (g.key === "es" ? "es" : "model")}
                disabled={saving || testing === (g.key === "es" ? "model" : "es")}
                onClick={() => runTest(g.key === "es" ? "es" : "model")}
              >
                {g.key === "es" ? "测试 ES 连接" : "测试报告模型连接"}
              </Button>
              {testResult && testResult.kind === (g.key === "es" ? "es" : "model") && (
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
          disabled={dirtyKeys.length === 0 || invalid}
        >
          保存{dirtyKeys.length > 0 ? `（${dirtyKeys.length} 项）` : ""}
        </Button>
      </div>
    </div>
  );
}
