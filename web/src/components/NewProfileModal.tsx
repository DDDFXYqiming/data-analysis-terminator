import { useEffect, useRef, useState } from "react";
import { Button, Input, Modal, Select } from "antd";
import { CopyOutlined, DatabaseOutlined, FileAddOutlined, FileExcelOutlined, UploadOutlined } from "@ant-design/icons";
import { checkBlankStructure, checkExistingIndex, checkProfileSource, createProfile, humanError, inspectData, type SourceCheck } from "../api";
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

export default function NewProfileModal({ profiles, onClose, onCreated, blankSource }: {
  profiles: ProfileMeta[];
  blankSource?: string;
  onClose: () => void;
  onCreated: (name: string, file?: File) => void;
}) {
  const [values, setValues] = useState({ name: "", title: "" });
  const identity = useProfileIdentity(values, profiles);
  const [mode, setMode] = useState<"blank" | "inspect" | "connect" | "copy">(blankSource ? "connect" : "inspect");
  const [blankProof, setBlankProof] = useState<Awaited<ReturnType<typeof checkBlankStructure>>>();
  const [blankError, setBlankError] = useState("");
  const [blankAttempt, setBlankAttempt] = useState(0);
  const [blankEngine, setBlankEngine] = useState<"duckdb" | "legacy">("duckdb");
  const [engine, setEngine] = useState<"duckdb" | "elasticsearch" | "legacy">("duckdb");
  const [analysis, setAnalysis] = useState<AnalysisDraft>({});
  const inspectFile = useRef<File | undefined>(undefined);
  const portable = mode === "connect" || mode === "inspect" && engine !== "legacy";
  const [index, setIndex] = useState("");
  const [checkedIndex, setCheckedIndex] = useState("");
  const [copySource, setCopySource] = useState<SourceCheck | null>(null);
  const [source, setSource] = useState<string>();
  const [fields, setFields] = useState<Candidate[]>([]);
  const [group, setGroup] = useState<string>();
  const [reading, setReading] = useState(false);
  const [fileName, setFileName] = useState("");
  const fileInput = useRef<HTMLInputElement>(null);
  const [showErrors, setShowErrors] = useState(false);
  const [error, setError] = useState("");
  const [sheets, setSheets] = useState<string[]>([]);
  const [activeSheet, setActiveSheet] = useState<string | null>(null);
  const [creating, setCreating] = useState(false);
  const inspection = useRef<AbortController | null>(null);
  const submitting = useRef(false);
  useEffect(() => () => inspection.current?.abort(), []);
  useEffect(() => {
    if (identity.conflict && !creating) document.getElementById("profile-name")?.focus();
  }, [identity.conflict, creating]);

  useEffect(() => {
    setCopySource(null);
    if (mode !== "copy" || !source) return;
    let current = true;
    void checkProfileSource(source).then(result => {
      if (current && result.profile === source) setCopySource(result);
    }).catch(() => {});
    return () => { current = false; };
  }, [mode, source]);

  useEffect(() => {
    if (!blankSource) return;
    const controller = new AbortController();
    setBlankProof(undefined);
    setBlankError("");
    void checkBlankStructure(blankSource, controller.signal).then(proof => {
      if (!controller.signal.aborted && proof.profile === blankSource) setBlankProof(proof);
    }).catch(e => { if (!controller.signal.aborted) setBlankError(humanError(e)); });
    return () => controller.abort();
  }, [blankSource, blankAttempt]);

  const clearInspection = () => {
    identity.clearError();
    inspection.current?.abort();
    inspection.current = null;
    setReading(false);
    setError("");
    setAnalysis({});
    setCheckedIndex("");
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

  const verifyIndex = async () => {
    const wanted = index.trim();
    if (!wanted || inspection.current) return;
    clearInspection();
    const controller = new AbortController();
    inspection.current = controller;
    setReading(true);
    try {
      const result = await checkExistingIndex(wanted, controller.signal);
      if (controller.signal.aborted) return;
      setCheckedIndex(result.index);
      setFields(result.fields.map(f => ({ ...f, type: f.type === "empty" ? "string" : f.type, selected: true, sample: [] })));
    } catch (e) {
      if (!controller.signal.aborted) setError(e instanceof Error ? e.message : "无法核对索引");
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
  const modeReady = !creating && (!blankSource || !!blankProof) &&
    (!portable || !analysis.filter || Boolean(analysis.value?.trim())) &&
    (mode === "blank" || (mode === "copy" ? !!source : !reading && picked.length > 0
      && (mode !== "connect" || checkedIndex === index.trim())));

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
        mode === "inspect" || mode === "connect" ? picked : undefined,
        !blankSource && portable ? analysis.group || undefined : mode === "inspect" ? group : undefined,
        mode === "connect" ? "elasticsearch" : mode === "blank" ? blankEngine === "duckdb" ? "duckdb" : undefined : mode === "inspect" && engine !== "legacy" ? engine : undefined,
        portable && !blankSource ? analysisParams(analysis) : undefined,
        mode === "connect" ? checkedIndex : undefined,
        blankProof ? { source: blankProof.profile, revision: blankProof.revision } : undefined,
      );
    } catch (e) {
      if (blankSource) setBlankError(humanError(e));
      else identity.fail(e);
      submitting.current = false;
      setCreating(false);
      return;
    }
    onCreated(identity.name, mode === "inspect" && portable ? inspectFile.current : undefined);
  };

  return (
    <Modal open centered title={blankSource ? "复制草稿结构并连接索引" : "新建方案"} width={mode === "inspect" || mode === "connect" ? 780 : 700}
      styles={{ body: { maxHeight: "70dvh", overflowY: "auto" } }}
      onCancel={() => {
        if (!submitting.current) {
          inspection.current?.abort();
          onClose();
        }
      }}
      onOk={submit} okText={blankSource ? "确认创建新方案" : "创建"} cancelText="取消" confirmLoading={creating}
      okButtonProps={{ disabled: !modeReady }} cancelButtonProps={{ disabled: creating }}
    >
      <div className="add-form new-profile-form">
        <ProfileIdentityFields prefix="profile" identity={identity} disabled={creating} showErrors={showErrors}
          onChange={(patch) => {
            identity.clearError();
            setValues((current) => ({ ...current, ...patch }));
          }} />
        {blankSource ? <div className="inspect-note">
          {blankProof ? <p>从「{blankProof.title}」复制 {blankProof.chapterCount} 章、{blankProof.sectionCount} 节及普通正文。</p>
            : !blankError && <p role="status">正在核对已保存的空白草稿…</p>}
          <p>只创建一个新方案，读已获准的现有索引。不会改原草稿、搬数据或复制成品。</p>
          {blankError && <p className="add-error" role="alert">{blankError}
            <Button type="link" size="small" onClick={() => setBlankAttempt(n => n + 1)}>重新核对草稿</Button>
          </p>}
        </div> : <><label>创建方式</label>
        <div className="new-profile-modes" role="radiogroup" aria-label="创建方式">
          {([
            ["inspect", FileExcelOutlined, "从表格创建", "Excel 或 CSV，默认本地分析"],
            ["connect", DatabaseOutlined, "连接现有索引", "使用部署已授权的 Elasticsearch"],
            ["blank", FileAddOutlined, "空白草稿", "先编排章节，稍后导入数据"],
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
        </div></>}

        {mode === "copy" && (
          <>
            <label htmlFor="profile-source">来源方案</label>
            <Select id="profile-source" value={source} allowClear showSearch={{ optionFilterProp: "label" }}
              disabled={creating} aria-describedby="profile-shared-index" placeholder="选择要复制的方案"
              options={profiles.map((p) => ({ value: p.name, label: p.description ? p.description + " · " + p.name : p.name }))}
              onChange={(value) => { identity.clearError(); setSource(value); }} />
            <div id="profile-shared-index">
              {copySource?.engine === "duckdb"
                ? "只复制字段、指标和报告结构，使用新的空本地数据集。原数据、版本和旧成品不复制，之后需导入数据。"
                : copySource?.engine === "elasticsearch" && copySource.index
                  ? <>继承原方案绑定的 Elasticsearch 索引「{copySource.index}」及范围；不会复制索引数据和旧成品。若索引允许写入，其他引用同一索引的方案也会受到影响。</>
                  : "只复制配置，不复制数据和旧成品。选中来源后核对其实际绑定；未核实时不要误以为得到独立数据。"}
            </div>
          </>
        )}
        {mode === "blank" && (
          <>
            <p className="add-hint">{blankEngine === "duckdb"
              ? "默认是空白本地草稿。先编排章节，之后可以添加字段、导入 Excel 或 CSV；不是以后任选引擎。"
              : "传统 Elasticsearch 草稿保留原专用索引配置。之后按原流程填写字段和导入，不会自动切换到本地。"}</p>
            <details>
              <summary>高级选项：传统 Elasticsearch 空白草稿</summary>
              <label><input type="radio" name="blank-engine" checked={blankEngine === "duckdb"} disabled={creating}
                onChange={() => setBlankEngine("duckdb")} />空白本地草稿（默认）</label>
              <label><input type="radio" name="blank-engine" checked={blankEngine === "legacy"} disabled={creating}
                onChange={() => setBlankEngine("legacy")} />传统 Elasticsearch 草稿</label>
            </details>
          </>
        )}
        {(!blankSource || blankProof) && (mode === "inspect" || mode === "connect") && (
          <div className="inspect-block">
            {mode === "connect" ? <>
              <label htmlFor="existing-index">现有索引名</label>
              <div className="inspect-file">
                <Input id="existing-index" value={index} maxLength={255} disabled={creating}
                  placeholder="请输入部署已授权的完整索引名" onChange={event => {
                    clearInspection();
                    setIndex(event.target.value);
                  }} />
                <Button disabled={creating || reading || !index.trim()} loading={reading}
                  onClick={() => void verifyIndex()}>核对索引</Button>
              </div>
              <p className="inspect-note">只读连接，不复制、不覆盖索引。仅核对字段和可读状态，不显示记录、地址或凭据。</p>
              {checkedIndex && <p className="inspect-note" role="status">已核对「{checkedIndex}」· {fields.length} 个可用字段</p>}
            </> : <>
            <p className="inspect-note">默认从本机文件分析，不需要启动 Elasticsearch。创建后还会核对导入，确认前不写入数据。</p>
            <details className="inspect-note">
              <summary>高级选项：使用 Elasticsearch</summary>
              <div className="file-source" role="radiogroup" aria-label="高级分析方式">
                {([["duckdb", "本地文件分析（默认）"], ["elasticsearch", "导入到专用 ES 索引"], ["legacy", "传统 ES 分组（兼容）"]] as const)
                  .map(([id, label]) => (
                    <label key={id}>
                      <input type="radio" name="engine" value={id} checked={engine === id}
                        disabled={creating} onChange={() => setEngine(id)} />{label}
                    </label>
                  ))}
              </div>
              {engine !== "duckdb" && <p>为新方案建立专用索引绑定。不会因 Elasticsearch 不可用而改用本地。</p>}
            </details>
            <input hidden ref={fileInput} type="file" accept=".xlsx,.xlsm,.xls,.csv"
              disabled={creating} onChange={(e) => {
                const file = e.target.files?.[0];
                e.target.value = "";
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
            </>}
            {error && <p className="add-error" role="alert">{error}</p>}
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
                        {mode === "inspect" && <div className="inspect-sample">{f.sample.join(" / ") || "前 20 行无样例"}</div>}
                      </div>
                      <select aria-label={f.name + "的类型"} value={f.type} disabled={creating || !f.selected || mode === "connect"}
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
                {!blankSource && (portable ? <FileAnalysis fields={picked} draft={analysis} change={setAnalysis} disabled={creating} /> : <>
                <label htmlFor="pool-group">首张统计表的分组字段（可选）</label>
                <Select id="pool-group" value={group} allowClear disabled={creating || !groups.length}
                  style={{ width: "100%" }}
                  placeholder={!selected.length ? "请先选择字段" : groups.length ? "默认按 " + groups[0].name + " 分组" : "无可分组字段，默认统计总条数"}
                  options={groups.map((f) => ({ value: f.name, label: f.name }))}
                  onChange={(value) => { identity.clearError(); setGroup(value); }} />
                </>)}
              </div>
            )}
          </div>
        )}
      </div>
    </Modal>
  );
}
