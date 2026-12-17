import { useEffect, useRef, useState } from "react";
import { Button, Modal, Select } from "antd";
import { CopyOutlined, FileAddOutlined, FileExcelOutlined, UploadOutlined } from "@ant-design/icons";
import { createProfile, inspectData } from "../api";
import { ProfileIdentityFields, useProfileIdentity } from "./ProfileIdentity";
import { fieldTypes } from "../fieldTypes";
import { FileAnalysis, analysisParams, keepSelections, type AnalysisDraft } from "./FileAnalysis";
import type { ProfileField } from "../api";
import type { ProfileMeta } from "../types";

type Candidate = Omit<ProfileField, "role"> & {
  role: ProfileField["role"] | "";
  selected: boolean;
  sample: string[];
};

function canGroup(field: Candidate) {
  return field.selected && ["string", "keyword"].includes(field.type) && field.role === "display";
}

export default function NewProfileModal({ profiles, onClose, onCreated }: {
  profiles: ProfileMeta[];
  onClose: () => void;
  onCreated: (name: string, file?: File) => void;
}) {
  const [values, setValues] = useState({ name: "", title: "" });
  const identity = useProfileIdentity(values, profiles);
  const [mode, setMode] = useState<"blank" | "inspect" | "copy">("inspect");
  const [engine, setEngine] = useState<"duckdb" | "elasticsearch" | "legacy">("duckdb");
  const [analysis, setAnalysis] = useState<AnalysisDraft>({});
  const inspectFile = useRef<File | undefined>(undefined);
  const portable = mode === "inspect" && engine !== "legacy";
  const [source, setSource] = useState<string>();
  const [fields, setFields] = useState<Candidate[]>([]);
  const [group, setGroup] = useState<string>();
  const [reading, setReading] = useState(false);
  const [fileName, setFileName] = useState("");
  const fileInput = useRef<HTMLInputElement>(null);
  const [showErrors, setShowErrors] = useState(false);
  const [error, setError] = useState("");
  /** #54：读表时告诉用户读的是哪张工作表（多表时别猜错） */
  const [sheets, setSheets] = useState<string[]>([]);
  const [activeSheet, setActiveSheet] = useState<string | null>(null);
  const [creating, setCreating] = useState(false);
  const inspection = useRef<AbortController | null>(null);
  const submitting = useRef(false);
  useEffect(() => () => inspection.current?.abort(), []);
  useEffect(() => {
    if (identity.conflict && !creating) document.getElementById("profile-name")?.focus();
  }, [identity.conflict, creating]);

  const clearInspection = () => {
    identity.clearError();
    inspection.current?.abort();
    inspection.current = null;
    setReading(false);
    setError("");
    setAnalysis({});
    inspectFile.current = undefined;
    setFileName("");
    setFields([]);
    setGroup(undefined);
    setSheets([]);
    setActiveSheet(null);
  };

  const readFile = async (file?: File) => {
    if (!file) return;
    clearInspection();
    setFileName(file.name);
    const controller = new AbortController();
    inspection.current = controller;
    setReading(true);
    try {
      const result = await inspectData(file, controller.signal);
      if (controller.signal.aborted) return;
      if (!result.fields.length) throw new Error("没有可用表头");
      inspectFile.current = file;
      setSheets(result.sheets ?? []);
      setActiveSheet(result.activeSheet ?? null);
      // 用途给一个**能直接用的默认值**：不选就谁也不给 role，`picked` 会
      // 一直是空的，而 `ready` 要求 `picked.length === selected.length`——
      // 结果是「创建」按钮永远禁用，界面上又没有任何提示说明缺什么。
      //
      // 规则跟「这一列本来适合干什么」一致：时间/数值列去算，文本列去展示。
      // 用户仍然可以逐列改。
      setFields(result.fields.map(({ name, type, sample }) => {
        const kind = type === "empty" ? "string" : type;
        return {
          name, type: kind, sample,
          selected: type !== "empty",
          role: kind === "string" ? "display" : "calculate",
        };
      }));
    } catch (e) {
      if (!controller.signal.aborted) setError(e instanceof Error ? e.message : "无法读取文件");
    } finally {
      if (!controller.signal.aborted) {
        inspection.current = null;
        setReading(false);
      }
    }
  };

  const changeFields = (next: Candidate[]) => {
    identity.clearError();
    setFields(next);
    setAnalysis(draft => keepSelections(draft, next.filter(f => f.selected).map(f => ({
      name: f.name, type: f.type, role: f.role || "display",
    }))));
    if (!next.some((f) => f.name === group && canGroup(f))) setGroup(undefined);
  };
  const update = (name: string, patch: Partial<Candidate>) =>
    changeFields(fields.map((f) => f.name === name ? { ...f, ...patch } : f));
  const selected = fields.filter((f) => f.selected);
  const groups = fields.filter(canGroup);
  const picked: ProfileField[] = selected.map(({ name, type, role }) => ({
    name, type, role: role || (["number", "integer", "float", "datetime", "date"].includes(type) ? "calculate" : "display"),
  }));
  const modeReady = !creating && (!portable || !analysis.filter || Boolean(analysis.value?.trim())) &&
    (mode === "blank" || (mode === "copy" ? !!source : !reading && picked.length > 0));

  const submit = async () => {
    if (!modeReady || inspection.current || submitting.current) return;
    if (!identity.ready) {
      setShowErrors(true);
      document.getElementById(identity.titleIssue ? "profile-title" : "profile-name")?.focus();
      return;
    }
    submitting.current = true;
    setCreating(true);
    identity.clearError();
    try {
      await createProfile(
        identity.name,
        mode === "copy" ? source : undefined,
        identity.title,
        mode === "inspect" ? picked : undefined,
        portable ? analysis.group || undefined : mode === "inspect" ? group : undefined,
        mode === "inspect" && engine !== "legacy" ? engine : undefined,
        portable ? analysisParams(analysis) : undefined,
      );
    } catch (e) {
      identity.fail(e);
      submitting.current = false;
      setCreating(false);
      return;
    }
    onCreated(identity.name, portable ? inspectFile.current : undefined);
  };

  return (
    <Modal open centered title="新建方案" width={mode === "inspect" ? 780 : 700}
      styles={{ body: { maxHeight: "70dvh", overflowY: "auto" } }}
      onCancel={() => {
        if (!submitting.current) {
          inspection.current?.abort();
          onClose();
        }
      }}
      onOk={submit} okText="创建" cancelText="取消" confirmLoading={creating}
      okButtonProps={{ disabled: !modeReady }} cancelButtonProps={{ disabled: creating }}
    >
      <div className="add-form new-profile-form">
        <ProfileIdentityFields prefix="profile" identity={identity} disabled={creating} showErrors={showErrors}
          onChange={(patch) => {
            identity.clearError();
            setValues((current) => ({ ...current, ...patch }));
          }} />
        <label>创建方式</label>
        <div className="new-profile-modes" role="radiogroup" aria-label="创建方式">
          {([
            ["inspect", FileExcelOutlined, "从表格创建", "提取字段，设置分析口径"],
            ["blank", FileAddOutlined, "空白创建", "先编排章节，稍后接入 ES"],
            ["copy", CopyOutlined, "复制方案", "沿用来源的字段与结构"],
          ] as const).map(([value, Icon, label, hint]) => (
            <label key={value} className={"new-profile-mode" + (mode === value ? " on" : "")}>
              <input
                type="radio"
                name="new-profile-mode"
                value={value}
                checked={mode === value}
                disabled={creating}
                onChange={() => {
                  if (mode === "inspect" && fields.length > 0) {
                    if (!window.confirm("切换会清空已读到的字段，继续吗？")) return;
                  }
                  clearInspection();
                  setSource(undefined);
                  setMode(value);
                }}
              />
              <Icon aria-hidden="true" />
              <b>{label}</b>
              <small>{hint}</small>
            </label>
          ))}
        </div>

        {mode === "copy" && (
          <>
            <label htmlFor="profile-source">来源方案</label>
            <Select id="profile-source" value={source} allowClear showSearch={{ optionFilterProp: "label" }}
              disabled={creating} aria-describedby="profile-shared-index" placeholder="选择要复制的方案"
              options={profiles.map((p) => ({ value: p.name, label: p.description ? p.description + " · " + p.name : p.name }))}
              onChange={(value) => { identity.clearError(); setSource(value); }} />
            <div id="profile-shared-index">
              本地方案只复制配置，使用新的空数据集。ES 方案与来源共用索引，导入或替换会影响其他引用该索引的方案。
            </div>
          </>
        )}
        {mode === "blank" && (
          <p className="add-hint">
            创建后直接进入新方案，可以先编排章节、保存草稿，再到「数据结构」页签加字段。
          </p>
        )}
        {mode === "inspect" && (
          <div className="inspect-block">
            <div className="file-source" role="radiogroup" aria-label="数据来源">
              {([["duckdb", "本地文件分析"], ["elasticsearch", "Elasticsearch"], ["legacy", "传统 ES 分组"]] as const)
                .map(([id, label]) => (
                  <label key={id}>
                    <input type="radio" name="engine" value={id} checked={engine === id}
                      disabled={creating} onChange={() => setEngine(id)} />{label}
                  </label>
                ))}
            </div>
            <p className="inspect-note">{engine === "duckdb"
              ? "数据保存在本机。下次导入可追加或替换，保留原版本，无需启动 Elasticsearch。"
              : "使用方案绑定的 Elasticsearch 索引。使用现有索引可直接打开原方案。"}</p>
            <input hidden ref={fileInput} type="file" accept=".xlsx,.xlsm,.xls,.csv"
              disabled={creating} onChange={(e) => {
                const file = e.target.files?.[0];
                e.target.value = ""; // 同名文件修正后也能重选
                void readFile(file);
              }} />
            <div className="inspect-file">
              <Button icon={<UploadOutlined />} disabled={creating} aria-describedby="inspect-tip"
                onClick={() => fileInput.current?.click()}>
                {fileName ? "更换文件" : "选择文件"}
              </Button>
              <span role="status">{reading ? "正在读取：" : ""}{fileName || "Excel 或 UTF-8 CSV"}</span>
            </div>
            <p className="inspect-note" id="inspect-tip">先读取表头和前 20 行。{portable ? "创建后核对导入，确认前不会写入明细。" : "创建后请另行导入。"}</p>
            {error && <p className="add-error" role="alert">{error}，请更换或重新选择文件。</p>}
            {!reading && !error && activeSheet && (
              <p className="inspect-note inspect-sheet-note">
                {sheets.length > 1
                  ? `这个文件有 ${sheets.length} 个工作表，读的是「${activeSheet}」。需要别的工作表，先在 Excel 里把它挪到第一张。`
                  : `读的是工作表「${activeSheet}」。`}
              </p>
            )}
            {fields.length > 0 && (
              <div className="inspect-result">
                <div className="pool-actions">
                  <span>已选 {selected.length} / {fields.length} 列</span>
                  {[true, false].map((value) => (
                    <Button key={String(value)} size="small" disabled={creating}
                      onClick={() => changeFields(fields.map((f) => ({ ...f, selected: value })))}>
                      {value ? "全选" : "全不选"}
                    </Button>
                  ))}
                  <select aria-label="批量设置已选字段用途" value="" disabled={creating || !selected.length}
                    onChange={(e) => {
                      const role = e.target.value as ProfileField["role"];
                      changeFields(fields.map((f) => f.selected ? { ...f, role } : f));
                    }}>
                    <option value="" disabled>批量设置用途</option>
                    <option value="display">已选列用于展示</option><option value="calculate">已选列用于计算</option>
                  </select>
                </div>
                <ul className="inspect-fields">
                  {fields.map((f) => (
                    <li key={f.name}>
                      <div>
                        <label><input type="checkbox" checked={f.selected} disabled={creating}
                          onChange={(e) => update(f.name, { selected: e.target.checked })} /> {f.name}</label>
                        <div className="inspect-sample">{f.sample.join(" / ") || "前 20 行无样例"}</div>
                      </div>
                      <select aria-label={f.name + "的类型"} value={f.type} disabled={creating || !f.selected}
                        onChange={(e) => update(f.name, { type: e.target.value as Candidate["type"] })}>
                        {fieldTypes.map(({ value, label }) => <option key={value} value={value}>{label}</option>)}
                      </select>
                      <select aria-label={f.name + "的用途"} value={f.role} disabled={creating || !f.selected}
                        onChange={(e) => update(f.name, { role: e.target.value as Candidate["role"] })}>
                        <option value="" disabled>请选择用途</option><option value="display">展示</option><option value="calculate">计算</option>
                      </select>
                    </li>
                  ))}
                </ul>
                {portable ? <FileAnalysis fields={picked} draft={analysis} change={setAnalysis} disabled={creating} /> : <>
                <label htmlFor="pool-group">首张统计表的分组字段（可选）</label>
                <Select id="pool-group" value={group} allowClear disabled={creating || !groups.length}
                  style={{ width: "100%" }}
                  placeholder={!selected.length ? "请先选择字段" : groups.length ? "默认按 " + groups[0].name + " 分组" : "无可分组字段，默认统计总条数"}
                  options={groups.map((f) => ({ value: f.name, label: f.name }))}
                  onChange={(value) => { identity.clearError(); setGroup(value); }} />
                </>}
              </div>
            )}
          </div>
        )}
      </div>
    </Modal>
  );
}
