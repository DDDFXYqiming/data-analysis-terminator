import { useEffect, useRef, useState } from "react";
import { Button, Checkbox, Tag } from "antd";
import { previewMetric } from "../api";
import { columnLabelFor, rowLabelFor } from "../ledgerLabels";
import type { LedgerSheet } from "../api";

type Choices = { groups: Map<string, string[]>; mock?: boolean; note?: string };
const isRecord = (value: unknown): value is Record<string, unknown> =>
  !!value && typeof value === "object" && !Array.isArray(value);

// XLSX 的列键按点号逐层取值。合并样本各行，避免首行缺值就漏掉整列。
function collectKeys(row: Record<string, unknown>, keys: Set<string>, prefix = "") {
  for (const [key, value] of Object.entries(row)) {
    if (!key || key.includes(".")) continue;
    const path = prefix + key;
    if (isRecord(value)) collectKeys(value, keys, `${path}.`);
    else keys.add(path);
  }
}

async function discover(profile: string, metric: Record<string, unknown>): Promise<Choices> {
  const groups = new Map<string, string[]>();
  try {
    const result = await previewMetric(profile, metric);
    if (result.requiresLLM) return { groups, note: "模型指标不自动试跑，可手动填写列键" };
    if (isRecord(result.data)) {
      for (const [name, value] of Object.entries(result.data)) {
        if (Array.isArray(value)) {
          const keys = new Set<string>();
          for (const row of value.slice(0, 500)) if (isRecord(row)) collectKeys(row, keys);
          if (keys.size) groups.set(name, [...keys]);
        } else if (isRecord(value) && Object.keys(value).length) {
          // 对应 xlsx_ledger._sheet_from_block 对字典的转换。
          groups.set(name, ["key", "count"]);
        }
      }
    }
    return {
      groups,
      mock: !!result.mock,
      note: groups.size ? undefined : "暂无可选字段，可手动填写列键",
    };
  } catch {
    return { groups, note: "字段读取失败，可手动填写列键" };
  }
}

export function createFieldLoader(
  profile: string,
  definitions: Record<string, Record<string, unknown>>,
) {
  const pending = new Map<string, Promise<Choices>>();
  return (id: string) => {
    if (!definitions[id])
      return Promise.resolve({
        groups: new Map<string, string[]>(),
        note: "未找到指标定义，可手动填写列键",
      });
    if (!pending.has(id)) pending.set(id, discover(profile, definitions[id]));
    return pending.get(id)!;
  };
}

export default function LedgerFields({
  metric,
  load,
  sheet,
  patch,
  auto,
}: {
  metric: string;
  auto: boolean;
  load: ReturnType<typeof createFieldLoader>;
  sheet: LedgerSheet;
  patch: (changes: Partial<LedgerSheet>) => void;
}) {
  const [choices, setChoices] = useState<Choices>();
  const [requested, setRequested] = useState(auto);
  const toggleRef = useRef<HTMLButtonElement | HTMLAnchorElement>(null);
  // 选择器只在「应用」时改工作表。外层手动编辑或切换表格后，不覆盖新列定义。
  const [draft, setDraft] = useState<{
    base: LedgerSheet;
    rows: string;
    selected: Set<string>;
  }>();
  const pending = draft?.base === sheet ? draft : undefined;
  const close = () => {
    setRequested(false);
    setDraft(undefined);
    toggleRef.current?.focus();
  };
  useEffect(() => {
    if (!requested) return;
    let active = true;
    setChoices(undefined);
    load(metric).then((result) => {
      if (active) setChoices(result);
    });
    return () => {
      active = false;
    };
  }, [metric, load, requested]);
  const toggle = (
    <Button ref={toggleRef} size="small" className="ledger-discover" aria-expanded={requested}
      onClick={() => requested ? close() : setRequested(true)}>
      {requested ? "收起指标字段" : "选择指标字段"}
    </Button>
  );
  if (!requested) return <div className="ledger-fields">{toggle}</div>;
  if (!choices) return <div className="ledger-fields">{toggle} <small role="status">正在读取指标字段…</small></div>;
  const { groups, mock, note } = choices;
  const source = pending?.rows ?? (sheet.rows || (groups.size === 1 ? [...groups.keys()][0] : ""));
  const keys = groups.get(source) ?? [];
  const original = new Set(sheet.columns.filter((c) => c.key.trim()).map((c) => c.key));
  const selected = pending?.selected ?? original;
  const unmatched = [...selected].filter((key) => !keys.includes(key));
  const changed = pending && (pending.rows !== sheet.rows || selected.size !== original.size ||
    [...selected].some((key) => !original.has(key)));
  const apply = () => {
    // 保留原有顺序、重复映射和自定义列名；新勾选的字段才使用默认中文名。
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
      {mock && <Tag color="warning">示例字段</Tag>}
      {note && <small>{note}</small>}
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
