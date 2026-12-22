import "./ImportDataModal.css";
import { useEffect, useRef, useState } from "react";
import { Button, Modal, Segmented, Upload, message } from "antd";
import { DownloadOutlined, InboxOutlined } from "@ant-design/icons";
import type { UploadFile } from "antd";
import { confirmAction, ImportWriteUncertain } from "../operations";
import { discardArchive, fetchProfile, readImportHeaders, saveFieldAliases, saveProfile, testConnection } from "../api";
import type { ConnectionTestResult } from "../api";
import type { DataImported, DatasetState, HeaderMatchRow } from "../api";
import { readBackup } from "../backup";
import { splitMappingRows } from "../importMapping";
import { ArchiveDetails } from "./ArchiveDetails";
import { getESMonthSource, type ESMonthSource } from "../api";
import ESMonthAppend from "./ESMonthAppend";
import { clearImportUpload, stagedImportHeaders, supportsResumableImport, uploadImportHeaders, type UploadPreview, type UploadProgress } from "../resumableImport";
import ImportDataSetup, { type ImportSetupChange, type ImportSetupPane } from "./ImportDataSetup";

const emptyTarget = { title: "", index: "", keys: [] as string[], revision: "", local: false,
  readOnly: false, editable: false, keyedReview: false, fields: [] as { value: string; label: string }[] };

function importTarget(detail: Awaited<ReturnType<typeof fetchProfile>>) {
  const data = detail.parts?.data ?? {};
  const title = detail.parts?.report?.title;
  const local = !!detail.dataset || data.engine === "duckdb";
  const readOnly = data.connected_read_only === true;
  const scoped = Array.isArray(data.row_filters) ? data.row_filters.length > 0 : !!data.row_filters;
  return {
    title: typeof title === "string" ? title.trim() : "",
    index: typeof data.es_index === "string" ? data.es_index.trim() : "",
    keys: Array.isArray(data.identity_fields)
      ? data.identity_fields.filter((k): k is string => typeof k === "string" && !!k) : [],
    revision: detail.revision,
    local,
    readOnly,
    editable: !local && !readOnly && !data.portable && !scoped,
    keyedReview: data.adapter === "field_pool" && !!data.field_types,
    fields: (detail.fields ?? []).filter(f => /^[A-Za-z_][A-Za-z0-9_]{0,127}$/.test(f.name))
      .map(f => ({ value: f.name, label: f.alias && f.alias !== f.name ? f.alias + "（" + f.name + "）" : f.name })),
  };
}

const importLimitMB = 100;
const archiveLimitMB = 512;

export default function ImportDataModal({
  profile,
  onClose,
  onImported,
  initialFile,
  onPreview,
  onOpenSettings,
}: {
  profile: string;
  onClose: () => void;
  onImported: (outcome?: "uncertain") => void;
  initialFile?: File;
  onPreview: () => void;
  onOpenSettings?: () => void;
}) {
  const [esMonthSource, setESMonthSource] = useState<ESMonthSource | null>(null);
  const [esMode, setESMode] = useState<"file" | "month">("file");
  const [esMonthBusy, setESMonthBusy] = useState(false);
  useEffect(() => {
    let active = true;
    setESMode("file"); setESMonthSource(null);
    void getESMonthSource(profile).then((source) => {
      if (active) setESMonthSource(source);
    }).catch(() => {});
    return () => { active = false; };
  }, [profile]);

  const [file, setFile] = useState<File | null>(null);
  const [columns, setColumns] = useState<string[] | null>(null);
  const [recreate, setRecreate] = useState(false);
  const [appendByContent, setAppendByContent] = useState(false);
  const [busy, setBusy] = useState(false);
  const [backingUp, setBackingUp] = useState(false);
  const [backupHint, setBackupHint] = useState("");
  const backupRequest = useRef<AbortController | null>(null);
  const [error, setError] = useState("");
  const errorRef = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (error) errorRef.current?.scrollIntoView({ block: "nearest" });
  }, [error]);
  const [result, setResult] = useState<DataImported | null>(null);
  const [preview, setPreview] = useState<UploadPreview | null>(null);
  const [overrides, setOverrides] = useState<Record<string, string>>({});
  const [reading, setReading] = useState(false);
  const [uploadProgress, setUploadProgress] = useState<UploadProgress | null>(null);
  const uploadRequest = useRef<AbortController | null>(null);
  const [saving, setSaving] = useState(false);
  const [esCheck, setEsCheck] = useState<ConnectionTestResult | null>(null);
  const [dataset, setDataset] = useState<DatasetState>();
  const [targetInfo, setTargetInfo] = useState(emptyTarget);
  const [setupPane, setSetupPane] = useState<ImportSetupPane>();
  useEffect(() => {
    let alive = true;
    setTargetInfo(emptyTarget);
    setSetupPane(undefined);
    setColumns(null);
    setAppendByContent(false);
    setDataset(undefined);
    setEsCheck(null);
    fetchProfile(profile).then((detail) => {
      if (!alive) return;
      const target = importTarget(detail);
      setTargetInfo(target);
      setDataset(detail.dataset);
      if (target.local) return;
      void testConnection("es", {})
        .then((r) => { if (alive) setEsCheck(r); })
        .catch((e) => { if (alive) setEsCheck({ ok: false, kind: "es", message: e instanceof Error ? e.message : String(e) }); });
    }).catch(() => { if (alive) setError("无法核对当前数据源，请关闭后重新打开。"); });
    return () => { alive = false; };
  }, [profile]);

  const saveMapping = async () => {
    if (!preview || saving) return;
    const changed = Object.entries(overrides).filter(([source, target]) => {
      const row = preview.mapping.rows.find((r) => r.source === source);
      if (!row) return false;
      return target !== "" && target !== row.target;
    });
    if (!changed.length) {
      message.info("这套映射和后端认出来的一样，没有需要存的");
      return;
    }
    const request = headerRequest.current;
    setSaving(true);
    try {
      const out = await saveFieldAliases(profile, Object.fromEntries(changed));
      if (file && request === headerRequest.current) {
        const head = await (preview.uploadToken ? stagedImportHeaders(profile, preview.uploadToken) : readImportHeaders(profile, file));
        if (request !== headerRequest.current) {
          discardArchive(head.archiveToken);
          return;
        }
        setPreview(head);
        if (head.archive) setOverrides(Object.fromEntries(head.mapping.rows.map(row => [
          row.source, row.status === "ambiguous" ? "" : row.target,
        ])));
      }
      message.success(`已存 ${out.changed.length} 条映射到方案`);
    } catch (err) {
      message.error(err instanceof Error ? err.message : String(err));
    } finally {
      setSaving(false);
    }
  };
  const submitting = useRef(false);
  const headerRequest = useRef(0);
  const archiveToken = preview?.archiveToken;
  const uploadToken = preview?.uploadToken;
  useEffect(() => () => discardArchive(archiveToken), [archiveToken]);

  useEffect(() => {
    headerRequest.current++;
    setReading(false);
    setColumns(null); setRecreate(false);
    setFile(null);
    setResult(null);
    setError("");
    setPreview(null);
    setOverrides({});
    setBackupHint("");
    setBackingUp(false);
    return () => {
      headerRequest.current++;
      uploadRequest.current?.abort();
      uploadRequest.current = null;
      backupRequest.current?.abort();
      backupRequest.current = null;
    };
  }, [profile]);

  const exportBackup = async () => {
    if (backupRequest.current || submitting.current) return;
    const request = new AbortController();
    backupRequest.current = request;
    setBackingUp(true);
    setBackupHint("正在核对记录，请稍候…");
    try {
      const response = await fetch(`/api/profiles/${encodeURIComponent(profile)}/backup`, { signal: request.signal });
      const { file, count, filename } = await readBackup(response);
      if (request.signal.aborted) return;
      const link = document.createElement("a");
      link.href = URL.createObjectURL(file);
      link.download = filename;
      link.click();
      setTimeout(() => URL.revokeObjectURL(link.href), 30_000);
      setBackupHint(`已生成 ${count} 条记录的备份，请确认文件已下载。`);
    } catch (err) {
      if (request.signal.aborted) return;
      const reason = err instanceof Error && !(err instanceof TypeError) ? err.message : "下载中断，请重新导出。";
      setBackupHint(reason);
      message.error(reason);
    } finally {
      if (backupRequest.current === request) {
        backupRequest.current = null;
        setBackingUp(false);
      }
    }
  };

  const readHeaders = async (picked: File) => {
    const request = ++headerRequest.current;
    uploadRequest.current?.abort();
    uploadRequest.current = null;
    setUploadProgress(null);
    setPreview(null);
    setOverrides({});
    const limit = /\.zip$/i.test(picked.name) ? archiveLimitMB : importLimitMB;
    if (picked.size > limit * 1024 * 1024) {
      setReading(false);
      setError(`文件超过 ${limit} MiB，请拆分后重新选择`);
      return;
    }
    setReading(true);
    const controller = new AbortController();
    uploadRequest.current = controller;
    try {
      const head = await uploadImportHeaders(profile, picked, controller.signal, (next) => {
        if (headerRequest.current === request) setUploadProgress(next);
      });
      if (headerRequest.current !== request) {
        discardArchive(head.archiveToken);
        return;
      }
      setPreview(head);
      setOverrides(Object.fromEntries(head.mapping.rows.map((row) => [
        row.source, row.status === "ambiguous" ? "" : row.target,
      ])));
    } catch (err) {
      if (headerRequest.current !== request) return;
      const reason = err instanceof TypeError
        ? supportsResumableImport(picked)
          ? "连接中断，已收到的分片会保留。联网后请重新选择同一文件。"
          : "连接中断，联网后请重新选择文件上传。"
        : err instanceof Error ? err.message : String(err);
      setError(`未完成上传或预检。${reason}`);
    } finally {
      if (headerRequest.current === request) {
        uploadRequest.current = null;
        setReading(false);
      }
    }
  };

  const mapping = preview?.mapping;
  const fieldLabel = (field: string) => mapping?.fieldLabels?.[field] ?? field;
  const claimed = new Set<string>();
  useEffect(() => {
    if (!initialFile) return;
    const request = headerRequest.current;
    queueMicrotask(() => {
      if (request !== headerRequest.current) return;
      setFile(initialFile);
      void readHeaders(initialFile);
    });
  }, [initialFile, profile]);

  const saveSetup = async (change: ImportSetupChange) => {
    if (saving || busy || !targetInfo.editable) return;
    setSaving(true);
    const request = headerRequest.current;
    try {
      const live = await fetchProfile(profile);
      const data = live.parts?.data;
      if (request !== headerRequest.current) return;
      if (!data || !importTarget(live).editable || live.revision !== targetInfo.revision) {
        throw new Error("方案设置已变化，请重新打开导入窗口核对。");
      }
      await saveProfile(profile, { data: { ...data, ...change } }, undefined, live.revision);
      const refreshed = await fetchProfile(profile);
      if (request !== headerRequest.current) return;
      setTargetInfo(importTarget(refreshed));
      setSetupPane(undefined);
      setColumns(null);
      setRecreate(false);
      setError("");
      if ("identity_fields" in change) setAppendByContent(false);
      if (file) void readHeaders(file);
      message.success("已保存本方案的导入设置");
    } finally {
      setSaving(false);
    }
  };

  const local = preview?.dataset || dataset;
  const needsIndex = !!targetInfo.revision && !targetInfo.local && !targetInfo.index;
  const needsIdentity = !!targetInfo.revision && !targetInfo.local && !targetInfo.keys.length;
  const setupBusy = busy || reading || saving || backingUp;
  const duplicates = new Set<string>();
  for (const target of Object.values(overrides)) {
    if (!target) continue;
    if (claimed.has(target)) duplicates.add(target);
    claimed.add(target);
  }
  const keys = !local && !recreate ? targetInfo.keys : [];
  const updating = !recreate && (local ? columns !== null : keys.length > 0 && !!targetInfo.keyedReview);
  const choices = [...claimed].filter(k => !targetInfo.keys.includes(k));
  const selected = columns === null && !local ? choices : (columns ?? []).filter(k => choices.includes(k));
  const mergeFields = updating ? selected : undefined;
  const missing = [...new Set([...(mapping?.required ?? []), ...keys])].filter(field => !claimed.has(field));
  const mergeModeSelected = !!local || recreate || keys.length > 0 || appendByContent;
  const { needsConfirm, autoMatched } = splitMappingRows(mapping?.rows, overrides);
  const problems = (preview?.check?.problems ?? []).filter((item) => item.kind !== "missing_required");
  const archiveComplete = Boolean(result && preview?.archive);
  const reused = !updating && !recreate && preview?.previousMapping &&
    Object.entries(preview.previousMapping).every(([key, value]) => overrides[key] === value)
    ? preview.reusableRows ?? 0 : 0;
  const canImport = !!targetInfo.revision && !needsIndex && !targetInfo.readOnly && local?.writable !== false &&
    file && preview && !result && !reading && !saving && !busy && !backingUp && !setupPane &&
    !(archiveToken && error) &&
    (!updating || !local || !!mergeFields?.length) && mergeModeSelected && !missing.length && !duplicates.size && !problems.some((item) => item.severity === "blocking");

  const submit = async () => {
    if (submitting.current || backupRequest.current || !canImport || !file) return;
    submitting.current = true;
    setBusy(true);
    setError("");
    setResult(null);
    try {
      const version = headerRequest.current;
      const done = await confirmAction({
        kind: "import", profile, revision: preview.revision, filename: preview.filename,
        sha256: preview.sha256, recreate, mapping: overrides, archiveToken, uploadToken, mergeFields,
        ...(appendByContent && !recreate && !local ? { appendByContent: true } : {}),
      }, () => version === headerRequest.current, uploadToken || (archiveToken && !updating) ? undefined : file);
      if (!done) return;
      clearImportUpload(profile, uploadToken);
      const stats = { ...done, ok: true, filename: preview.filename } as DataImported;
      setResult(stats);
      setBackupHint("");
      if (stats.total === 0 && reused) {
        message.success("本批已导入，无需重复写入");
        return;
      } else if (stats.total === 0) {
        message.warning("导入完成，但一条记录都没读到 —— 检查表头是否与所选字段一致");
      } else if (stats.failed > 0) {
        message.warning(`导入完成，${stats.failed} 条失败`);
      } else if (stats.added !== undefined) {
        message.success(`新增 ${stats.added} 条、更新 ${stats.updated ?? 0} 条、跳过 ${stats.skipped ?? 0} 条`);
      } else {
        message.success(`已导入 ${stats.success} 条`);
      }
      if (stats.added !== 0 || stats.updated !== 0) onImported();
    } catch (err) {
      if (err instanceof ImportWriteUncertain) onImported("uncertain");
      const detail = err instanceof Error ? err.message : String(err);
      setError(archiveToken && !/请先核对索引|勿重复提交/.test(detail)
        ? detail + " 请核对导入结果，重试前重新选择 ZIP。" : detail);
    } finally {
      submitting.current = false;
      setBusy(false);
    }
  };

  const fileList: UploadFile[] = file
    ? [{ uid: "picked", name: file.name, status: "done" as const }]
    : [];

  return (
    <Modal
      title={
        <div className="import-modal-title">
          <span>导入数据到 {targetInfo.title || profile}</span>
          {local ? <span className="import-modal-index">
            本地文件 · {result?.dataset ? `v${result.dataset.version}` : local.version ? `v${local.version} · ${local.rowCount} 行` : "尚未导入"}
          </span> : targetInfo.index && <span className="import-modal-index">写入位置 <code>{targetInfo.index}</code></span>}
        </div>
      }
      open
      onCancel={busy || esMonthBusy ? undefined : onClose}
      closable={!busy && !esMonthBusy}
      centered={Boolean(preview?.archive)}
      className={preview?.archive ? "archive-modal" : undefined}
      width={preview?.archive ? 580 : 520}
      footer={esMode === "month" ? [
        <Button key="cancel" disabled={esMonthBusy} onClick={onClose}>关闭</Button>,
      ] : [
        <Button key="cancel" disabled={busy} onClick={onClose}>
          关闭
        </Button>,
        result ? <Button key="preview" type="primary" onClick={onPreview}>查看统计结果</Button> :
        <Button
          key="go"
          type="primary"
          loading={busy}
          disabled={!canImport}
          onClick={() => void submit()}
        >
          {busy ? "处理中…" : updating ? "核对合并变化" : "开始导入"}
        </Button>,
      ]}
    >
      {esMonthSource && <Segmented
        aria-label="导入方式"
        value={esMode} disabled={busy || esMonthBusy}
        onChange={setESMode}
        options={[{ label: "上传文件", value: "file" }, { label: "从 Elasticsearch 补月", value: "month" }]}
      />}
      {esMode === "month" && esMonthSource ? <ESMonthAppend
        profile={profile} endpoints={esMonthSource} onBusy={setESMonthBusy}
        onImported={onImported} onPreview={onPreview}
      /> : <>
      <p className="inspect-note">
        {!targetInfo.revision ? "正在核对数据源…" : targetInfo.local ? "先核对列名和行数。导入成功后才会启用新版本，失败不会替换原数据。"
          : "先核对表头映射。合并更新只更新标识相同记录的所选列，其他记录保留。"}
      </p>
      {!result && (needsIdentity || needsIndex) && <div className="import-setup-guide">
        {needsIdentity && <div>
          <p>系统还不知道用哪一列区分每条记录，暂不能按工单号合并。</p>
          <div className="import-setup-actions">
            {targetInfo.editable && <Button size="small" disabled={setupBusy} onClick={() => setSetupPane("identity")}>去设置记录标识</Button>}
            {!targetInfo.readOnly && <Button size="small" type="link" disabled={setupBusy} onClick={() => {
              setSetupPane(undefined);
              setColumns(null);
              setRecreate(false);
              setAppendByContent(true);
            }}>先按整行追加导入</Button>}
          </div>
        </div>}
        {needsIndex && <div>
          <p>还没选这份方案的写入位置。先选好，再导入，避免把数据写错地方。</p>
          {targetInfo.editable && <Button size="small" disabled={setupBusy} onClick={() => setSetupPane("index")}>去配置索引</Button>}
        </div>}
        {!targetInfo.editable && <p>{targetInfo.readOnly ? "这是只读方案，不能设置写入位置或导入。"
          : "这份方案的来源范围受保护，请在可写方案中配置后导入。"}</p>}
        <details>
          <summary>技术细节</summary>
          {needsIdentity && <div><code>identity_fields</code>：用于合并更新的记录标识字段。</div>}
          {needsIndex && <div><code>data.es_index</code>：本方案写入的具体 Elasticsearch 索引，不沿用系统默认。</div>}
        </details>
      </div>}
      {setupPane && targetInfo.editable && <ImportDataSetup key={setupPane} pane={setupPane}
        fields={targetInfo.fields} keys={targetInfo.keys} busy={saving}
        close={() => setSetupPane(undefined)} save={saveSetup} />}
      {local && !result && <details className="dataset-details">
        <summary>本地数据集 · {local.datasetId.slice(-8)} · 版本记录</summary>
        <code>{local.datasetId}</code>
        {local.versions.map(item => <div key={item.version}>
          v{item.version} · {new Date(item.createdAt).toLocaleString("zh-CN")} ·
          {item.mode === "merge" ? "合并" : item.mode === "append" ? "追加" : item.mode === "replace" ? "替换" : "首次导入"} {item.imported} 行 · 共 {item.rowCount} 行
        </div>)}
      </details>}
      {local?.writable === false && <div role="alert">此方案只读引用已有数据集，请从原方案更新。</div>}
      {esCheck && !esCheck.ok && (
        <div className="import-check" role="alert">
          <div className="import-check-item blocking">
            <div className="import-check-msg">
              <span className="import-check-dot">✕</span>
              数据源（Elasticsearch）连不上，现在导入会失败。
            </div>
            <div className="import-check-fix">
              它是一台能按订单号/字段查询的数据库服务，方案的统计和报告都从这个地址取数。检查数据源地址（默认 http://127.0.0.1:9200）是否写对、ES 是否已启动，再回来重试。
              {esCheck.message ? <div>诊断：{esCheck.message}</div> : null}
            </div>
            {onOpenSettings && (
              <Button size="small" className="import-es-settings-btn" onClick={onOpenSettings}>去设置里检查数据源</Button>
            )}
          </div>
        </div>
      )}
      <Upload.Dragger
        className="import-upload"
        accept=".xlsx,.xlsm,.xls,.csv,.zip"
        maxCount={1}
        fileList={fileList}
        beforeUpload={(picked) => {
          setFile(picked);
          setResult(null);
          setError("");
          setColumns(null); setRecreate(false);
          void readHeaders(picked);
          return false;
        }}
        onRemove={() => {
          headerRequest.current++;
          uploadRequest.current?.abort();
          uploadRequest.current = null;
          setUploadProgress(null);
          setReading(false);
          setColumns(null); setRecreate(false);
          setError("");
          setFile(null);
          setResult(null);
          setPreview(null);
          setOverrides({});
        }}
        disabled={busy || saving}
      >
        <p className="ant-upload-drag-icon">
          <InboxOutlined />
        </p>
        <p className="ant-upload-text">点这里选 Excel / CSV / ZIP，或拖进来</p>
        <p className="ant-upload-hint">
          单表上限 {importLimitMB} MiB，CSV 需 UTF-8 编码<br />
          ZIP 内的 XLSX / CSV 按列名合并，压缩包上限 {archiveLimitMB} MiB，解压后合计上限 1 GiB
        </p>
      </Upload.Dragger>
      {error && <div className="import-error" role="alert" ref={errorRef}>{error}
        {local && <div>{local.version ? `上次有效版本 v${local.version} · ${local.rowCount} 行。可重新打开核对。` : "尚无已发布版本。"}</div>}
      </div>}
      {local && !updating && preview?.rowCount !== undefined && !result && (
        <p className="import-note" role="status">
          本次 {preview.rowCount - reused} 行 · {!local.version ? "导入" : recreate ? "替换" : "追加"}后共 {preview.rowCount - reused + (recreate ? 0 : local.rowCount)} 行
          · 将发布 v{local.version + 1}
        </p>
      )}
      {!local && !updating && preview && !preview.archive && !result && (
        <p className="import-note" role="status">
          {preview.sourceRows === undefined
            ? "预检未核准文件的总行数。"
            : `文件解析出 ${preview.sourceRows} 行。`}
          这不是有效写入数，也不表示有多少条会新增或更新；请以执行回执为准。
        </p>
      )}
      {reading && uploadProgress && <p className="import-note" role="status">
        {uploadProgress.phase === "fingerprint" ? "正在识别文件内容，核对是否有可续传分片…"
          : uploadProgress.phase === "verify" ? "分片已上传，正在核对完整性和表头…"
          : uploadProgress.phase === "legacy" ? "当前浏览器地址不支持断线续传，正在使用普通上传…"
          : `已确认 ${uploadProgress.received}/${uploadProgress.total} 个分片${uploadProgress.resumed ? `（接续已有 ${uploadProgress.resumed} 个）` : ""}`}
      </p>}
      {reading && !uploadProgress && <p className="import-note" role="status">
        {file && /\.zip$/i.test(file.name) ? "正在核对压缩包内每张表的列名和行数…" : "正在读表头…"}
      </p>}
      {!!reused && <p className="import-note">
        已核实 {reused} 行，{reused === preview?.archive?.rows ? "本批无需重复写入" : "仅写入新增表格"}。
      </p>}
      {preview?.archive && (
        <ArchiveDetails summary={result?.archive ?? preview.archive} result={result} />
      )}

      {!archiveComplete && !result && (local || targetInfo.revision) && <div className="import-method" role="radiogroup" aria-label="导入方式">
        <div className="import-method-title">导入方式</div>
        {local ? (
          <div className={`import-method-option${!updating && !recreate ? " is-selected" : ""}`}>
            <label className="import-method-label">
              <input type="radio" name="import-method" checked={!updating && !recreate} disabled={busy || backingUp}
                aria-describedby={`import-method-merge-${profile}`}
                onChange={() => { setColumns(null); setRecreate(false); setAppendByContent(false); }} />
              <span>追加新明细（默认）</span>
            </label>
            <p className="import-method-desc" id={`import-method-merge-${profile}`}>
              保留上期明细。重复批次或重复行标识会被拒绝。
            </p>
          </div>
        ) : !targetInfo.keys.length && (
          <div className={`import-method-option${!recreate && appendByContent ? " is-selected" : ""}`}>
            <label className="import-method-label">
              <input type="radio" name="import-method" checked={!recreate && appendByContent} disabled={busy || backingUp}
                aria-describedby={`import-method-merge-${profile}`}
                onChange={() => { setColumns(null); setRecreate(false); setAppendByContent(true); }} />
              <span>按整行追加（不按工单号更新）</span>
            </label>
            <p className="import-method-desc" id={`import-method-merge-${profile}`}>
              保留其他记录。整行内容不同，即使工单号相同也可能新增；如需按工单合并，请先配置记录标识。
            </p>
          </div>
        )}
        {(local ? local.version > 0 : targetInfo.keys.length > 0) && <div className={`import-method-option${!recreate && (updating || !local) ? " is-selected" : ""}`}>
          <label className="import-method-label">
            <input type="radio" name="import-method" checked={!recreate && (updating || !local)} disabled={busy || !targetInfo.keys.length}
              onChange={() => { setRecreate(false); setColumns(local ? [] : null); }} />
            {local ? "按标识合并更新" : "按标识合并更新（默认）"}
          </label>
          <p className="import-method-desc">{targetInfo.keys.length
            ? `按 ${targetInfo.keys.join(" + ")} 匹配。${local || targetInfo.keyedReview
                ? "新记录整行新增，已有记录仅更新勾选列，空值会清空原值。"
                : "沿用此旧方案的原合并设置，不支持逐列预估。"}`
            : "未设置行标识。请用含唯一编号的文件新建方案，一单多行可使用组合标识。"}</p>
          {updating && <fieldset className="merge-fields" disabled={busy}>
            <legend>选择要覆盖的列，提交后先核对变化</legend>
            {!local && !selected.length && <p>已有记录不变，只新增未匹配的记录。</p>}
            {choices.map(k => <label key={k}><input type="checkbox" checked={selected.includes(k)}
              onChange={e => setColumns(e.target.checked ? [...selected, k] : selected.filter(v => v !== k))} /> {fieldLabel(k)}</label>)}
          </fieldset>}
        </div>}
        <div className={`import-method-option import-recreate${recreate ? " is-selected" : ""}`}>
          <label className="import-method-label">
            <input
              type="radio"
              name="import-method"
              checked={recreate}
              disabled={busy}
              aria-describedby={`import-method-replace-${profile}`}
              onChange={() => { setColumns(null); setRecreate(true); setAppendByContent(false); }}
            />
            <span>{local ? "用完整文件替换" : "重建索引，整份替换现有数据"}</span>
          </label>
          <p className="import-method-desc" id={`import-method-replace-${profile}`}>
            {local ? "新版本只包含本次导入的记录，历史版本仍保留。" : "删除整个索引后重建，只保留这次导入的记录。"}
          </p>
        </div>
        {recreate && !local && (
          <div className="import-replace-risk" role="alert">
            <div className="import-replace-risk-head">整份替换会删掉目标索引里的全部旧记录</div>
            <ul className="import-replace-risk-list">
              <li>共用这个索引的方案下次取数或生成会用替换后的数据；已保存的报告成品不会更改。</li>
              <li>这次导入没带上的记录会被删除，且不能撤销。</li>
              <li>点「开始导入」后还会再弹一次确认；建议先导出一次备份。</li>
            </ul>
            <div className="import-backup-row">
              <Button
                type="link"
                size="small"
                className="import-backup-link"
                icon={<DownloadOutlined />}
                disabled={busy}
                loading={backingUp}
                onClick={() => void exportBackup()}
              >
                先导出一次备份（JSONL）
              </Button>
              <span className="import-backup-hint" role="status">
                {backupHint || "把当前索引里的全部记录下载到本机。"}
              </span>
            </div>
          </div>
        )}
      </div>}

      {(problems.length > 0 || missing.length > 0 || duplicates.size > 0) && (
        <div className="import-check" role="alert">
          {problems.map((p, i) => (
            <div key={i} className={`import-check-item ${p.severity}`}>
              <div className="import-check-msg">
                <span className="import-check-dot">{p.severity === "blocking" ? "✕" : "!"}</span>
                {p.message}
              </div>
              <div className="import-check-fix">怎么改：{p.fix}</div>
            </div>
          ))}
          {missing.length > 0 && (
            <div className="import-check-item blocking">
              <div className="import-check-msg">缺少必填列：{missing.map(fieldLabel).join("、")}</div>
              <div className="import-check-fix">
                在下方把对应的列映射到这些字段。文件里没有的列，请补上后重新选择文件。
              </div>
            </div>
          )}
          {duplicates.size > 0 && (
            <div className="import-check-item blocking">
              <div className="import-check-msg">多列指向同一字段：{[...duplicates].map(fieldLabel).join("、")}</div>
              <div className="import-check-fix">每个字段只保留一列，多余的列请选择「不使用这一列」。</div>
            </div>
          )}
        </div>
      )}
      {preview && preview.check?.format && (preview.check.format.sheetCount ?? 0) > 1 && (
        <p className="import-note">
          这个文件有 {preview.check.format.sheetCount} 个工作表，读的是「
          {preview.check.format.activeSheet}」。
        </p>
      )}
      {preview && !archiveComplete && (
        <div className="import-map">
          <div className="import-map-head">
            <span className="import-map-title">表头映射</span>
            <span className="import-map-hint">
              {preview.archive ? "基准表的列名" : "文件里的列名"} → 方案字段。有推荐值的已经选好，只需要确认标出来的行；没对上的可以手动指，选「不使用」则不导入这一列。
            </span>
          </div>
          {(() => {
            const renderRow = (row: HeaderMatchRow) => {
              const chosen = overrides[row.source] ?? "";
              const ambiguous = Boolean(chosen) && duplicates.has(chosen);
              const recommended = chosen === row.target && row.status !== "ambiguous";
              return (
                <tr key={row.source} className={ambiguous ? "import-map-ambiguous" : undefined}>
                  <td title={row.source}>{row.source || "（空表头）"}</td>
                  <td className="import-map-sample" title={(row.samples ?? []).join(" / ")}>
                    {(row.samples ?? []).length ? (
                      <>
                        <span className="import-map-sample-v">{row.samples?.[0]}</span>
                        {row.sampleType && row.sampleType !== "text" && (
                          <span className={`import-map-type ${row.sampleType}`}>
                            {row.sampleType === "datetime"
                              ? "日期"
                              : row.sampleType === "number"
                                ? "数字"
                                : row.sampleType === "mixed"
                                  ? "混合"
                                  : row.sampleType === "empty"
                                    ? "空"
                                    : row.sampleType}
                          </span>
                        )}
                      </>
                    ) : (
                      <span className="import-map-badge dim">空</span>
                    )}
                  </td>
                  <td>
                    <select
                      value={chosen}
                      aria-label={`${row.source || "该列"}对应的字段`}
                      disabled={busy || saving || Boolean(result) || !row.source.trim()}
                      onChange={(e) => {
                        const target = e.target.value;
                        setOverrides((prev) => ({ ...prev, [row.source]: target }));
                        setError("");
                        setResult(null);
                      }}
                    >
                      <option value="">（不使用这一列）</option>
                      {preview.mapping.fields.map((f) => (
                        <option key={f} value={f}>
                          {fieldLabel(f)}
                          {preview.mapping.required.includes(f) ? "（必填）" : ""}
                        </option>
                      ))}
                    </select>
                  </td>
                  <td>
                    {ambiguous ? (
                      <span className="import-map-badge warn">有冲突，请确认</span>
                    ) : chosen ? (
                      <>
                        {recommended && <span className="import-map-badge recommend" title="按列名、别名或写法对应自动推荐，已默认选好">推荐</span>}
                        <span className="import-map-badge ok">
                          {chosen !== row.target ? "手动指定" :
                            row.status === "exact" ? "同名" :
                            row.status === "alias" ? "别名" :
                            row.status === "normalized" ? "写法不同" : "手动指定"}
                        </span>
                      </>
                    ) : (
                      <span className="import-map-badge dim">未对应</span>
                    )}
                  </td>
                </tr>
              );
            };
            return (
              <>
                {needsConfirm.length > 0 && (
                  <div className="import-map-group import-map-group-confirm">
                    <div className="import-map-group-title">
                      <span className="import-map-badge warn">需要确认</span>
                      <span>{needsConfirm.length} 列需要你确认</span>
                    </div>
                    <table className="import-map-table">
                      <thead>
                        <tr>
                          <th>文件里的列</th>
                          <th>样例</th>
                          <th>对应字段</th>
                          <th>状态</th>
                        </tr>
                      </thead>
                      <tbody>{needsConfirm.map(renderRow)}</tbody>
                    </table>
                  </div>
                )}
                {autoMatched.length > 0 && (
                  <details className="import-map-auto">
                    <summary>
                      已按推荐选好 {autoMatched.length} 列，点开核对或修改
                    </summary>
                    <table className="import-map-table">
                      <thead>
                        <tr>
                          <th>文件里的列</th>
                          <th>样例</th>
                          <th>对应字段</th>
                          <th>状态</th>
                        </tr>
                      </thead>
                      <tbody>{autoMatched.map(renderRow)}</tbody>
                    </table>
                  </details>
                )}
              </>
            );
          })()}
          <div className="import-map-save">
            <Button size="small" disabled={busy || saving || Boolean(result) || duplicates.size > 0} onClick={saveMapping}>
              {saving ? "保存中…" : preview.archive ? "保存映射并重新预检 ZIP" : "把这套映射存进方案"}
            </Button>
            <span className="import-map-hint">
              {preview.archive ? "会按新别名重新上传、对齐各表。" : "存了以后同名的列不用再指。只影响这个方案。"}
            </span>
          </div>
          {preview.mapping.rows.filter((r) => !(overrides[r.source] ?? "")).length > 0 && (
            <p className="import-note">
              文件里有 {preview.mapping.rows.filter((r) => !(overrides[r.source] ?? "")).length}{" "}
              列没有对应字段，不会被导入。
            </p>
          )}
        </div>
      )}

      {result && (
        <div className="import-result">
          <div>
            {result.dataset ? `本地数据 v${result.dataset.version} 已启用，共 ${result.dataset.rowCount} 行`
              : <>索引 <code>{result.index || "（未返回）"}</code>{result.targetRows !== undefined && ` · 写后核对共 ${result.targetRows} 行`}</>}
          </div>
          {(!archiveComplete || result.added !== undefined) && <div>
            读到 <strong>{result.total}</strong> 条，{result.added !== undefined
              ? <>新增 <strong>{result.added}</strong> 条、更新 <strong>{result.updated ?? 0}</strong> 条、跳过 <strong>{result.skipped ?? 0}</strong> 条</>
              : <>成功 <strong>{result.success}</strong> 条</>}
            {result.failed > 0 && <> ，失败 <strong>{result.failed}</strong> 条</>}
          </div>}
          {result.added === 0 && result.updated === 0 && <div className="import-note">没有记录变化，保留现有数据{result.dataset ? "版本" : ""}。</div>}
          {result.recreated && !result.dataset && <div className="import-note">索引已按勾选重建</div>}
          {(result.fieldsRecognized?.length ?? 0) > 0 && (
            <div className="import-note">
              已识别 {result.fieldsRecognized!.length} 个字段：{result.fieldsRecognized!.join("、")}。可到「数据结构」页查看或修改。
            </div>
          )}
          {result.conversionIssues && (
            <div className="import-conv">
              <div className="import-conv-head">
                {result.conversionIssues.total} 个值转不过去，已写成空
              </div>
              <ul className="import-conv-list">
                {Object.entries(result.conversionIssues.byField ?? {}).map(([field, reasons]) => (
                  <li key={field}>
                    <code>{field}</code>
                    {Object.entries(reasons).map(([reason, count]) => (
                      <span key={reason}>
                        {" "}
                        — {reason} {count} 处
                      </span>
                    ))}
                  </li>
                ))}
              </ul>
              {(result.conversionIssues.examples ?? []).length > 0 && (
                <div className="import-conv-rows">
                  例如：
                  {(result.conversionIssues.examples ?? []).map((ex, i) => (
                    <span key={i}>
                      {i > 0 ? "、" : ""}
                      第 {ex.row} 行 <code>{ex.field}</code>
                    </span>
                  ))}
                </div>
              )}
              <div className="import-conv-hint">
                请修正源文件中的值。内容变化后重新导入可能新增记录，如需整份替换请先备份。
              </div>
            </div>
          )}
        </div>
      )}
      </>}
    </Modal>
  );
}
