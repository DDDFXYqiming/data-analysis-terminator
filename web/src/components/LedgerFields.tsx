import { useEffect, useState } from "react";
import { Button, Checkbox, Tag } from "antd";
import { previewMetric } from "../api";
import { columnLabelFor } from "../ledgerLabels";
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
  if (!requested)
    return (
      <Button size="small" className="ledger-discover" onClick={() => setRequested(true)}>
        选择指标字段
      </Button>
    );
  if (!choices) return <small>正在读取指标字段…</small>;
  const { groups, mock, note } = choices;
  const source = sheet.rows || (groups.size === 1 ? [...groups.keys()][0] : "");
  const keys = groups.get(source) ?? [];
  const columns = sheet.columns.filter((c) => c.key.trim());
  const unmatched = columns.filter((c) => !keys.includes(c.key));
  return (
    <div className="ledger-fields">
      {mock && <Tag color="warning">示例字段</Tag>}
      {note && <small>{note}</small>}
      {groups.size > 0 && (
        <>
          <small>取数来源</small>
          {[...groups.keys()].map((rows) => (
            <Button
              key={rows}
              size="small"
              type={sheet.rows === rows ? "primary" : "default"}
              onClick={() => patch({ rows })}
            >
              {rows}
            </Button>
          ))}
          {keys.length ? (
            keys.map((key) => (
              <Checkbox
                key={key}
                checked={columns.some((c) => c.key === key)}
                onChange={(e) =>
                  patch({
                    rows: source,
                    columns: e.target.checked
                      ? [
                          ...sheet.columns.filter((c) => c.key.trim() || c.label.trim()),
                          { key, label: columnLabelFor(key), options: {} },
                        ]
                      : sheet.columns.filter((c) => c.key !== key),
                  })
                }
              >
                {key}
                {columnLabelFor(key) !== key && <small className="ledger-key-cn">{columnLabelFor(key)}</small>}
              </Checkbox>
            ))
          ) : (
            <small>请选择取数来源，或手动输入数组键</small>
          )}
          {keys.length > 0 && unmatched.length > 0 && (
            <Tag color="warning">
              样本未包含 {unmatched.map((c) => c.key).join("、")}，请试跑确认
            </Tag>
          )}
        </>
      )}
    </div>
  );
}
