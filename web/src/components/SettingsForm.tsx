import { useEffect, useMemo, useState } from "react";
import { Alert, Button, Input, InputNumber, Select, Spin, Switch, message } from "antd";
import { fetchSettings, saveSettings, testConnection, type ConnectionTestResult } from "../api";
import { HintIcon } from "./HintIcon";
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

  const load = async () => {
    setLoading(true);
    setError(null);
    try {
      const data = await fetchSettings();
      setPayload(data);
      const init: Record<string, FieldVal> = {};
      for (const [k, v] of Object.entries(data.settings)) {
        // masked 项不预填：显示空，代表「保持原值不变」
        init[k] = v.masked ? "" : v.value ?? "";
      }
      setDraft(init);
    } catch (e: any) {
      setError(e.message || String(e));
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    load();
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

  const handleSave = async () => {
    if (!payload || dirtyKeys.length === 0) return;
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
      message.success(`已写入 .env（${res.written} 项），部分配置需重启后端生效`);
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

  return (
    <div className="settings-form">
      {payload.groups.map((g) => (
        <div className="settings-group" key={g.key}>
          <div className="settings-group-label">{g.label}</div>
          {g.fields
            .map((k) => {
              const meta = payload.settings[k] ?? {
                masked: false,
                filled: false,
                value: "",
              };
              const val = draft[k];
              const changed = dirtyKeys.includes(k);
              return (
                <div className="settings-row" key={k}>
                  <label className="settings-key">
                    <code>{k}</code>
                    {changed && (
                      <span className="settings-dirty" title="有未保存的修改">
                        ●
                      </span>
                    )}
                    {/* 只有真已设置（`filled`）的隐藏项才挂问号。
                        未设置时挂一个「已设置」的说明是误报 —— 那比不解释更糟。 */}
                    {meta.masked && meta.filled && (
                      <HintIcon
                        text={
                          <>
                            已设置，原值已隐藏。
                            <br />
                            留空保持不变，填入新值并保存后才会替换。
                          </>
                        }
                        placement="left"
                      />
                    )}
                  </label>
                  <div className="settings-control">
                    {SELECT_KEYS[k] ? (
                      <div>
                        <Select
                          value={String(val ?? SELECT_KEYS[k][0].value)}
                          onChange={(v) => setDraft((p) => ({ ...p, [k]: v }))}
                          style={{ width: 260 }}
                          options={SELECT_KEYS[k].map((o) => ({
                            value: o.value,
                            label: o.label,
                          }))}
                        />
                        <div className="settings-hint">
                          {SELECT_KEYS[k].find((o) => o.value === String(val))?.hint}
                        </div>
                      </div>
                    ) : BOOL_KEYS.has(k) ? (
                      <Switch
                        checked={asBool(val)}
                        onChange={(c) => setDraft((p) => ({ ...p, [k]: c }))}
                      />
                    ) : NUM_KEYS.has(k) ? (
                      <InputNumber
                        value={val === "" || val === undefined ? undefined : Number(val)}
                        onChange={(n) => setDraft((p) => ({ ...p, [k]: n ?? "" }))}
                        style={{ width: 200 }}
                      />
                    ) : (
                      <Input
                        type={meta.masked ? "password" : "text"}
                        value={String(val ?? "")}
                        placeholder={
                          meta.masked
                            ? meta.filled
                              ? `${meta.preview || "已设置"} — 留空保持不变`
                              : "未设置"
                            : ""
                        }
                        onChange={(e) => setDraft((p) => ({ ...p, [k]: e.target.value }))}
                      />
                    )}
                  </div>
                </div>
              );
            })}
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
                {g.key === "es" ? "测试 ES 连接" : "测试模型连接"}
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
      ))}
      <div className="settings-actions">
        <Button onClick={load} disabled={saving}>
          重新读取
        </Button>
        <Button
          type="primary"
          onClick={handleSave}
          loading={saving}
          disabled={dirtyKeys.length === 0}
        >
          保存{dirtyKeys.length > 0 ? `（${dirtyKeys.length} 项）` : ""}
        </Button>
      </div>
    </div>
  );
}
