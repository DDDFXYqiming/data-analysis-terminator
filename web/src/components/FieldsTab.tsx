
import { useLayoutEffect, useImperativeHandle, useState } from "react";
import { Alert, Button, Empty, Input, Modal, Select, message } from "antd";
import { ArrowDownOutlined, ArrowUpOutlined, DeleteOutlined, DownloadOutlined, PlusOutlined, ReloadOutlined } from "@ant-design/icons";
import { fetchFieldImpact, humanError, saveProfileFields } from "../api";
import { HintIcon } from "./HintIcon";
import { fieldTypes as TYPES } from "../fieldTypes";

function roleForType(type: string): "measure" | "dimension" {
  return ["number", "integer", "float"].includes(type) ? "measure" : "dimension";
}

export type FieldDef = {
  name: string;
  type: string;
  role: "dimension" | "measure";
  required: boolean;
  alias?: string;
  format?: string;
  stable?: string;
  default?: string;
  sample?: string;
  notEmpty?: boolean;
};

const DATE_FORMATS = [
  { value: "", label: "自动识别" },
  { value: "%Y-%m-%d", label: "2026-12-13" },
  { value: "%Y/%m/%d", label: "2026/12/13" },
  { value: "%Y年%m月%d日", label: "2026年12月13日" },
  { value: "%Y-%m", label: "2026-12" },
  { value: "%Y/%m", label: "2026/12" },
  { value: "%Y年%m月", label: "2026年12月" },
  { value: "%d/%m/%Y", label: "13/12/2026" },
  { value: "%m/%d/%Y", label: "12/13/2026" },
];

function isDateType(type: string): boolean {
  return type === "date" || type === "datetime";
}

function losingByTypeChange(row: Draft, nextType: string): string | null {
  if (row.type === nextType) return null;
  const lost: string[] = [];
  const isDate = (t: string) => t === "datetime" || t === "date";
  if (isDate(row.type) && !isDate(nextType) && row.format) {
    lost.push("日期格式");
  }
  if (!lost.length) return null;
  return `改成「${TYPES.find((t) => t.value === nextType)?.label ?? nextType}」会清掉${lost.join("、")}。继续吗？`;
}

export type FieldDraft = Draft;
type Draft = FieldDef & { key: string };

function ruleSummary(row: Draft): string {
  const name = row.alias || row.name || "当前字段";
  if (row.required && row.notEmpty) {
    return `「${name}」：源文件必须包含这一列，并且每个单元格都不能为空。`;
  }
  if (row.required) {
    return `「${name}」：源文件必须包含这一列，已提供但未填写的单元格允许留空。`;
  }
  if (row.notEmpty) {
    return `「${name}」：源文件可以没有这一列，如果存在，这一列的空单元格会被拦截。`;
  }
  return `「${name}」：源文件可以没有这一列，也不检查这一列的单元格是否为空。`;
}

let seq = 0;
const nextKey = () => `f${++seq}`;

function toDraft(fields: FieldDef[]): Draft[] {
  return fields.map((f) => ({
    ...f,
    alias: f.alias ?? "",
    format: f.format ?? "",
    stable: stableKey(f),
    default: f.default ?? "",
    sample: f.sample ?? "",
    notEmpty: f.notEmpty ?? false,
    key: nextKey(),
  }));
}

function stableKey(field: FieldDef & { key?: string }): string {
  return field.stable ?? field.key ?? "";
}

export default function FieldsTab({
  manual,
  initialDraft,
  onDraftState,
  saveRef,
  profile,
  fields,
  onSaved,
  onImport,
  disabled,
}: {
  manual: boolean;
  initialDraft?: Draft[];
  onDraftState: (state: { dirty: boolean; saving: boolean; value?: Draft[] }) => void;
  saveRef: React.Ref<(revision?: string) => Promise<boolean>>;
  profile: string;
  fields: FieldDef[];
  onSaved: (fields: FieldDef[]) => void;
  onImport: () => void;
  disabled?: boolean;
}) {
  const [draft, setDraft] = useState<Draft[]>(() => initialDraft ? initialDraft.map(row => ({ ...row, key: nextKey() })) : toDraft(fields));
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");
  const [advanced, setAdvanced] = useState(false);
  const [focusedRule, setFocusedRule] = useState<string | null>(null);
  const [shownFor, setShownFor] = useState(profile);
  const [syncedFrom, setSyncedFrom] = useState(fields);

  if (shownFor !== profile) {
    setShownFor(profile);
    setAdvanced(false);
    setFocusedRule(null);
    setDraft(toDraft(fields));
    setSyncedFrom(fields);
    setError("");
  } else if (fields !== syncedFrom && !draft.length && fields.length) {
    setSyncedFrom(fields);
    setDraft(toDraft(fields));
  }

  const dirty =
    draft.length !== fields.length ||
    draft.some((d, i) => {
      const o = fields[i];
      return (
        !o ||
        d.name !== o.name ||
        d.type !== o.type ||
        d.required !== o.required ||
        (d.alias ?? "") !== (o.alias ?? "") ||
        (d.format ?? "") !== (o.format ?? "") ||
        d.stable !== stableKey(o) ||
        (d.default ?? "") !== (o.default ?? "") ||
        (d.sample ?? "") !== (o.sample ?? "") ||
        (d.notEmpty ?? false) !== (o.notEmpty ?? false)
      );
    });

  const patch = (key: string, changes: Partial<Draft>) =>
    setDraft((rows) => rows.map((r) => (r.key === key ? { ...r, ...changes } : r)));

  const move = (index: number, delta: number) =>
    setDraft((rows) => {
      const next = [...rows];
      const to = index + delta;
      if (to < 0 || to >= next.length) return rows;
      [next[index], next[to]] = [next[to], next[index]];
      return next;
    });

  const addRow = () =>
    setDraft((rows) => [
      ...rows,
      { key: nextKey(), name: "", type: "string", role: "dimension", required: false, alias: "", format: "", stable: "", default: "", sample: "" },
    ]);

  const removeRow = async (key: string) => {
    const row = draft.find((r) => r.key === key);
    const onDisk = row && fields.some((f) => f.name === row.name);
    if (onDisk && row?.name.trim()) {
      try {
        const impact = await fetchFieldImpact(profile, row.name, "delete");
        if (impact.count > 0) {
          const owners = impact.byOwner.map((g) => `· ${g.owner}：${g.count} 处`).join("\n");
          const lines = [
            `「${row.name}」还被 ${impact.count} 处引用：`,
            owners,
            "",
            "删掉之后这些地方取数会失效（不报错，只是数字变空）。",
            "如果只是想改名字，请直接改「字段名」——保存时会自动同步所有引用。",
            "",
            "确定要删吗？",
          ];
          if (!window.confirm(lines.join("\n"))) return;
        }
      } catch {
      }
    }
    setDraft((rows) => rows.filter((r) => r.key !== key));
  };

  useLayoutEffect(() => {
    onDraftState({ dirty, saving, value: dirty ? draft : undefined });
  }, [dirty, saving, onDraftState, draft]);

  const confirmReset = () => Modal.confirm({
    title: "放弃数据结构的全部未保存改动？",
    content: "将恢复到上次保存的内容，此后做的修改会丢失。",
    okText: "放弃改动",
    okButtonProps: { danger: true },
    cancelText: "继续编辑",
    onOk: reset,
  });

  const reset = () => {
    setDraft(toDraft(fields));
    setError("");
  };

  const save = async (revision?: string) => {
    if (saving || disabled) return false;
    setSaving(true);
    setError("");
    try {
      const saved = await saveProfileFields(
        profile,
        draft.map(({ key: _key, stable, ...rest }) => ({ ...rest, key: stable ?? "" })),
        revision,
      );
      setDraft(toDraft(saved.fields));
      onSaved(saved.fields);
      message.success("字段定义已保存");
      return true;
    } catch (e) {
      setError(humanError(e));
      message.error(humanError(e));
      return false;
    } finally {
      setSaving(false);
    }
  };
  useImperativeHandle(saveRef, () => save);

  const exportTemplate = () => {
    if (dirty) {
      message.warning("字段定义有未保存的改动，请先保存再导出");
      return;
    }
    // 不用 fetch + blob：中文文件名靠服务端的 RFC 5987 头，前端再拼一遍容易错。
    const url = `/api/profiles/${encodeURIComponent(profile)}/template`;
    const a = document.createElement("a");
    a.href = url;
    a.download = "";
    document.body.appendChild(a);
    a.click();
    a.remove();
  };

  if (!manual) return (
    <div className="fields-tab">
      <div className="fields-head">
        <h2>数据结构</h2>
        <span className="fields-count">{draft.length} 个字段{dirty ? " · 未保存" : ""}</span>
        <Button size="small" onClick={exportTemplate} disabled={dirty || disabled || !draft.length}>导出模板</Button>
      </div>
      {error && <Alert type="error" showIcon message={error} className="fields-error" />}
      {draft.length ? <table className="block-table">
        <thead><tr><th>字段</th><th>类型</th><th>要求</th></tr></thead>
        <tbody>{draft.map(field => (
          <tr key={field.key}>
            <td>{field.alias || field.name || "未命名"}</td>
            <td>{TYPES.find(t => t.value === field.type)?.label ?? field.type}</td>
            <td>{field.required ? "必填" : "可选"}</td>
          </tr>
        ))}</tbody>
      </table> : <Empty description="暂无字段定义" />}
    </div>
  );

  if (!fields.length && !draft.length) {
    return (
      <div className="fields-tab">
        <Empty
          image={Empty.PRESENTED_IMAGE_SIMPLE}
          description={
            <div className="fields-empty">
              <div>这份方案还没有字段定义。</div>
              <div className="fields-empty-hint">
                可以手动加第一个字段，或在新建时从 Excel / CSV 读表提取。
              </div>
            </div>
          }
        >
          <Button icon={<PlusOutlined />} onClick={addRow}>
            手动添加字段
          </Button>
          <Button onClick={onImport} disabled={disabled}>导入数据</Button>
        </Empty>
      </div>
    );
  }

  return (
    <div className="fields-tab">
      <div className="fields-head">
        <div className="fields-title">
          <b>字段定义</b>
          <span
            className={"draft-state" + (dirty ? " is-dirty" : "")}
            role="status"
            aria-live="polite"
            title={dirty ? "草稿有未保存的改动，按 Ctrl+S 保存" : "草稿已保存"}
          >
            {dirty ? "未保存" : "已保存"}
          </span>
          <span className="fields-count">
            {draft.length} 个字段
          </span>
        </div>
        <div className="fields-actions">
          <Button size="small" aria-expanded={advanced} onClick={() => setAdvanced(!advanced)}
            title="日期格式、默认值、示例和空值要求">
            {advanced ? "收起高级字段" : "高级字段"}
          </Button>
          <Button size="small" disabled={saving || disabled || dirty} onClick={onImport}>
            {dirty ? "请先保存字段再导入" : "导入数据"}
          </Button>
          <Button size="small" icon={<PlusOutlined />} onClick={addRow} disabled={saving || disabled}>
            加一行
          </Button>
          <Button size="small" icon={<ReloadOutlined />} danger onClick={confirmReset} disabled={!dirty || saving || disabled}>
            放弃未保存改动
          </Button>
          <Button
            size="small"
            icon={<DownloadOutlined />}
            onClick={exportTemplate}
            disabled={saving || disabled || dirty}
            title={dirty ? "先保存字段定义，导出的模板才会一致" : "按当前字段定义导出一张空白 Excel"}
          >
            {dirty ? "保存后可导出模板" : "导出模板"}
          </Button>
        </div>
      </div>

      <p className="fields-note fields-note-hint">
        <HintIcon
          placement="right"
          text="这里的字段会被导入、指标和模板共用。改顺序会改变表格默认列序，但不会改变已有引用。"
        />
      </p>
      <div className="fields-rule-hint" role="status">
        {(() => {
          const row = draft.find((item) => item.key === focusedRule);
          return row ? ruleSummary(row) : "「必须有此列」检查表头，「单元格非空」检查内容。两者可以分别设置。";
        })()}
      </div>

      {error && <Alert type="error" showIcon message={error} className="fields-error" />}

      <table className="fields-table">
        <thead>
          <tr>
            <th className="fields-col-name">字段名</th>
            <th className="fields-col-alias">来源表头</th>
            <th className="fields-col-type">类型</th>
            <th hidden={!advanced} className="fields-col-fmt">日期格式</th>
            <th className="fields-col-req">
              必须有此列
              <HintIcon placement="bottom" text="只检查源文件是否包含这一列，不要求该列每个单元格都有值。" />
            </th>
            <th hidden={!advanced} className="fields-col-default">
              默认值
              <HintIcon
                placement="bottom"
                text="导入时缺这一列就补上这个值；留空表示缺失即缺失。必填项不能配默认值——把缺失悄悄补上会掩盖源数据不全。"
              />
            </th>
            <th hidden={!advanced} className="fields-col-sample" title="只用于说明这一列大概长什么样，永远不会写进数据">
              示例
            </th>
            <th hidden={!advanced} className="fields-col-nonempty">
              单元格非空
              <HintIcon placement="bottom" text="只在列存在时检查空单元格。源文件没有这一列时，不会因此额外报空值。" />
            </th>
            <th className="fields-col-order">
              <span className="sr-only">调整顺序</span>
            </th>
          </tr>
        </thead>
        <tbody>
          {draft.map((row, index) => (
            <tr key={row.key} onFocusCapture={() => setFocusedRule(row.key)}
              onBlurCapture={(e) => {
                if (!e.currentTarget.contains(e.relatedTarget as Node | null)) setFocusedRule(null);
              }}>
              <td>
                <Input
                  size="small"
                  value={row.name}
                  disabled={saving || disabled}
                  placeholder="如 借阅量"
                  onChange={(e) => patch(row.key, { name: e.target.value })}
                />
              </td>
              <td>
                <Input
                  size="small"
                  value={row.alias ?? ""}
                  disabled={saving || disabled}
                  placeholder="留空同上"
                  onChange={(e) => patch(row.key, { alias: e.target.value })}
                />
              </td>
              <td>
                <Select
                  size="small"
                  value={row.type}
                  disabled={saving || disabled}
                  style={{ width: "100%" }}
                  options={TYPES}
                  onChange={(value) => {
                    const warning = losingByTypeChange(row, value);
                    if (warning && !window.confirm(warning)) return;
                    patch(row.key, {
                      type: value,
                      role: roleForType(value),
                      format: value === "datetime" || value === "date" ? row.format : "",
                    });
                  }}
                />
              </td>
              <td hidden={!advanced}>
                {isDateType(row.type) ? (
                  <Select
                    size="small"
                    value={row.format || ""}
                    disabled={saving || disabled}
                    style={{ width: "100%" }}
                    options={DATE_FORMATS}
                    onChange={(value) => patch(row.key, { format: value })}
                  />
                ) : (
                  <span className="fields-fmt-na" title="只有日期类型需要格式">
                    —
                  </span>
                )}
              </td>
              <td style={{ textAlign: "center" }}>
                <input
                  type="checkbox"
                  checked={row.required}
                  disabled={saving || disabled}
                  aria-label={`${row.name || "该字段"}是否要求源文件包含此列`}
                  title={ruleSummary(row)}
                  onChange={(e) => {
                    if (e.target.checked && row.default && !advanced &&
                      !window.confirm("设为必填会清除该字段的默认值，是否继续？")) return;
                    patch(row.key, {
                      required: e.target.checked,
                      ...(e.target.checked ? { default: "" } : {}),
                    });
                  }}
                />
              </td>
              <td hidden={!advanced}>
                <Input
                  size="small"
                  value={row.default ?? ""}
                  disabled={saving || disabled || row.required}
                  placeholder={row.required ? "必填项不可设" : "留空不补"}
                  title={row.required ? "必填项不能配默认值" : "导入时缺这一列就写这个值；留空表示缺失即缺失"}
                  onChange={(e) => patch(row.key, { default: e.target.value })}
                />
              </td>
              <td hidden={!advanced}>
                <Input
                  size="small"
                  value={row.sample ?? ""}
                  disabled={saving || disabled}
                  placeholder="举例"
                  title="只用于说明这一列大概长什么样，永远不会写进数据"
                  onChange={(e) => patch(row.key, { sample: e.target.value })}
                />
              </td>
              <td hidden={!advanced} style={{ textAlign: "center" }}>
                <input
                  type="checkbox"
                  checked={row.notEmpty ?? false}
                  disabled={saving || disabled}
                  aria-label={`${row.name || "该字段"}是否要求单元格非空`}
                  title={ruleSummary(row)}
                  onChange={(e) => patch(row.key, { notEmpty: e.target.checked })}
                />
              </td>
              <td className="fields-col-order">
                <Button
                  size="small"
                  type="text"
                  aria-label="上移"
                  disabled={index === 0 || saving || disabled}
                  icon={<ArrowUpOutlined />}
                  onClick={() => move(index, -1)}
                />
                <Button
                  size="small"
                  type="text"
                  aria-label="下移"
                  disabled={index === draft.length - 1 || saving || disabled}
                  icon={<ArrowDownOutlined />}
                  onClick={() => move(index, 1)}
                />
                <Button
                  size="small"
                  type="text"
                  danger
                  aria-label="删除"
                  disabled={saving || disabled}
                  icon={<DeleteOutlined />}
                  onClick={() => removeRow(row.key)}
                />
              </td>
            </tr>
          ))}
        </tbody>
      </table>

      {draft.length === 0 && (
        <div className="fields-empty-inline">
          <span>至少要保留一个字段。</span>
          <Button size="small" icon={<ReloadOutlined />} danger onClick={confirmReset}>
            放弃未保存改动
          </Button>
        </div>
      )}
    </div>
  );
}
