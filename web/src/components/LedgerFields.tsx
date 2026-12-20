import { useEffect, useRef, useState } from "react";
import { Button, Checkbox, Tag } from "antd";
import { cancelPreview, previewMetric } from "../api";
import { columnLabelFor, rowLabelFor } from "../ledgerLabels";
import type { LedgerSheet } from "../api";
import type { ModuleSchema } from "../types";
import { fieldChoices, ledgerTrialKey, observedGroups, type FieldChoices } from "../ledgerFieldChoices";

type Trial = { status: "running" | "timeout" | "cancelled" | "error" | "empty" | "model" }
  | { status: "ready"; choices: FieldChoices };

export function createFieldLoader(
  definitions: Record<string, Record<string, unknown>>, modules: ModuleSchema[],
  observed: Map<string, Map<string, string[]>>,
) {
  const catalog = new Map(modules.map(module => [module.name, module]));
  return (id: string) => fieldChoices(catalog.get(String(definitions[id]?.module ?? "")), observed.get(id));
}

export default function LedgerFields({ profile, metric, definition, load, sheet, patch, suspended, modelRequired, dataVersion }: {
  profile: string;
  metric: string;
  definition?: Record<string, unknown>;
  load: ReturnType<typeof createFieldLoader>;
  sheet: LedgerSheet;
  patch: (changes: Partial<LedgerSheet>) => void;
  suspended?: boolean;
  modelRequired?: boolean;
  dataVersion: number;
}) {
  const [requested, setRequested] = useState(false);
  const [trial, setTrial] = useState<Trial>();
  const inFlight = useRef<{ controller: AbortController; key: string; timer: ReturnType<typeof setTimeout> } | undefined>(undefined);
  const toggleRef = useRef<HTMLButtonElement | HTMLAnchorElement>(null);
  const [draft, setDraft] = useState<{ base: LedgerSheet; rows: string; selected: Set<string> }>();
  const stop = () => {
    const current = inFlight.current;
    if (!current) return;
    inFlight.current = undefined;
    clearTimeout(current.timer);
    current.controller.abort();
    void cancelPreview(profile, current.key, "metrics").catch(() => {});
  };
  useEffect(() => {
    setTrial(undefined);
    return stop;
  }, [metric, profile, definition, dataVersion, suspended]);
  const start = async () => {
    if (!definition || suspended || modelRequired || inFlight.current) return;
    const controller = new AbortController();
    const key = ledgerTrialKey();
    const timer = setTimeout(() => {
      stop();
      setTrial({ status: "timeout" });
    }, 45_000);
    inFlight.current = { controller, key, timer };
    setTrial({ status: "running" });
    try {
      const result = await previewMetric(profile, definition, false, undefined, undefined, { key, signal: controller.signal });
      if (inFlight.current?.key !== key) return;
      if (result.requiresLLM) setTrial({ status: "model" });
      else if (result.mock || result.error) setTrial({ status: "error" });
      else {
        const observed = observedGroups(result.data);
        const choices = fieldChoices(undefined, observed, result.result_schema);
        setTrial(observed.size ? { status: "ready", choices } : { status: "empty" });
      }
    } catch {
      if (inFlight.current?.key === key) setTrial({ status: "error" });
    } finally {
      if (inFlight.current?.key === key) {
        clearTimeout(timer);
        inFlight.current = undefined;
      }
    }
  };
  const pending = draft?.base === sheet ? draft : undefined;
  const close = () => {
    stop();
    setTrial(undefined);
    setRequested(false);
    setDraft(undefined);
    toggleRef.current?.focus();
  };
  const toggle = (
    <Button ref={toggleRef} size="small" className="ledger-discover" aria-expanded={requested}
      onClick={() => requested ? close() : setRequested(true)}>
      {requested ? "收起指标字段" : "选择指标字段"}
    </Button>
  );
  if (!requested) return <div className="ledger-fields">{toggle}</div>;
  const { groups, origins } = trial?.status === "ready" ? trial.choices : load(metric);
  const source = pending?.rows ?? (sheet.rows || (groups.size === 1 ? [...groups.keys()][0] : ""));
  const keys = groups.get(source) ?? [];
  const original = new Set(sheet.columns.filter((c) => c.key.trim()).map((c) => c.key));
  const selected = pending?.selected ?? original;
  const unmatched = [...selected].filter((key) => !keys.includes(key));
  const changed = pending && (pending.rows !== sheet.rows || selected.size !== original.size ||
    [...selected].some((key) => !original.has(key)));
  const apply = () => {
    const columns = sheet.columns.filter((c) => c.key.trim() ? selected.has(c.key) : c.label.trim());
    for (const key of selected) {
      if (!original.has(key)) columns.push({ key, label: columnLabelFor(key), options: {} });
    }
    patch({ rows: source, columns });
    close();
  };
  return (
    <div className="ledger-fields">
      {toggle}
      {source && origins.has(source) && <Tag>{origins.get(source) === "observed" ? "当前所见结果字段" : "模块定义字段（未取数）"}</Tag>}
      {(!groups.size || source && !groups.has(source)) && <small>当前结果集没有可用字段提示，可手动填写列键。</small>}
      {modelRequired || trial?.status === "model" ? <small>该试跑可能调用模型，请在指标试跑页核对范围后确认。</small> : <>
        <Button size="small" disabled={!definition || suspended || trial?.status === "running"} onClick={() => void start()}>
          {trial?.status && !["ready", "running"].includes(trial.status) ? "重试读取字段" : "试跑读取字段"}
        </Button>
        <small>试跑将查询该指标及其上游；部分指标需要全量扫描。</small>
      </>}
      {trial?.status === "running" && <>
        <small role="status">正在试跑读取字段…</small>
        <Button size="small" onClick={() => { stop(); setTrial({ status: "cancelled" }); }}>取消字段试跑</Button>
      </>}
      {trial?.status === "timeout" && <small role="status">字段试跑超时，已取消本次等待。可重试或手动填写。</small>}
      {trial?.status === "cancelled" && <small role="status">已取消字段试跑。</small>}
      {trial?.status === "error" && <small role="status">真实取数失败，未使用示例数据。可重试或手动填写。</small>}
      {trial?.status === "empty" && <small role="status">试跑没有返回可用行字段。</small>}
      {groups.size > 0 && (
        <>
          <div className="ledger-sources" role="group" aria-label="取数来源">
            <span>取数来源</span>
            {[...groups.keys()].map((rows) => (
              <Button
                key={rows}
                size="small"
                aria-pressed={source === rows}
                onClick={() => setDraft({ base: sheet, rows, selected })}
              >
                {rowLabelFor(rows)}
                {rowLabelFor(rows) !== rows && <code>{rows}</code>}
              </Button>
            ))}
          </div>
          {keys.length ? (
            <div className="ledger-field-options" role="group" aria-label={`${rowLabelFor(source)}的字段`}>
              {keys.map((key) => {
                const name = columnLabelFor(key);
                return (
                  <Checkbox
                    key={key}
                    aria-label={name === key ? key : `${name}，${key}`}
                    checked={selected.has(key)}
                    onChange={(e) => {
                      const next = new Set(selected);
                      if (e.target.checked) next.add(key);
                      else next.delete(key);
                      setDraft({ base: sheet, rows: source, selected: next });
                    }}
                  >
                    <span className="ledger-key-cn">{name}</span>
                    {name !== key && <code>{key}</code>}
                  </Checkbox>
                );
              })}
            </div>
          ) : (
            <small>请选择取数来源，或手动输入数组键</small>
          )}
          {keys.length > 0 && unmatched.length > 0 && (
            <Tag color="warning">
              样本未包含 {unmatched.join("、")}，请试跑确认
            </Tag>
          )}
          <div className="ledger-field-actions">
            <span role="status">已选 {selected.size} 项{changed ? " · 尚未应用" : ""}</span>
            <Button onClick={close}>取消</Button>
            <Button disabled={!changed || !selected.size || !keys.length}
              onClick={apply}>应用到当前表</Button>
          </div>
        </>
      )}
    </div>
  );
}
