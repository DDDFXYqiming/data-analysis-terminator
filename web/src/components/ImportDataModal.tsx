import { useEffect, useRef, useState } from "react";
import { Button, Modal, Upload, message } from "antd";
import { DownloadOutlined, InboxOutlined } from "@ant-design/icons";
import type { UploadFile } from "antd";
import { confirmAction } from "../operations";
import { readImportHeaders, saveFieldAliases, testConnection } from "../api";
import type { ConnectionTestResult } from "../api";
import type { DataImported, HeaderPreview } from "../api";

const importLimitMB = 100;

/** 导入前预览映射，重建索引需单独勾选。 */
export default function ImportDataModal({
  profile,
  onClose,
  onImported,
  onOpenSettings,
}: {
  profile: string;
  onClose: () => void;
  onImported: () => void;
  /** #51：ES 连不上时给一个「去设置里检查数据源」的入口 */
  onOpenSettings?: () => void;
}) {
  const [file, setFile] = useState<File | null>(null);
  const [recreate, setRecreate] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [result, setResult] = useState<DataImported | null>(null);
  const [preview, setPreview] = useState<HeaderPreview | null>(null);
  /** 用户改过的行：source -> target。空串 = 这一列不要。 */
  const [overrides, setOverrides] = useState<Record<string, string>>({});
  const [reading, setReading] = useState(false);
  const [saving, setSaving] = useState(false);
  /** #51：弹窗一打开就探活，别等导入时才报「先启动 ES」 */
  const [esCheck, setEsCheck] = useState<ConnectionTestResult | null>(null);

  const saveMapping = async () => {
    if (!preview || saving) return;
    const changed = Object.entries(overrides).filter(([source, target]) => {
      const row = preview.mapping.rows.find((r) => r.source === source);
      // 用户没动过这一行（和后端给的建议一样）就不存
      if (!row) return false;
      return target !== "" && target !== row.target;
    });
    if (!changed.length) {
      message.info("这套映射和后端认出来的一样，没有需要存的");
      return;
    }
    setSaving(true);
    try {
      const out = await saveFieldAliases(profile, Object.fromEntries(changed));
      if (file) {
        const head = await readImportHeaders(profile, file);
        setPreview(head);
      }
      message.success(`已存 ${out.changed.length} 条映射到档案`);
    } catch (err) {
      message.error(err instanceof Error ? err.message : String(err));
    } finally {
      setSaving(false);
    }
  };
  const submitting = useRef(false);
  const headerRequest = useRef(0);

  useEffect(() => {
    // 换档案时把上一次的结果清掉，否则会把 A 档案的条数显示在 B 上。
    headerRequest.current++;
    setReading(false);
    setRecreate(false);
    setFile(null);
    setResult(null);
    setError("");
    setPreview(null);
    setOverrides({});
  }, [profile]);

  // #51：弹窗一打开就探活 ES —— 等到点「开始导入」才 503「先启动 ES」太晚
  useEffect(() => {
    let alive = true;
    setEsCheck(null);
    testConnection("es", {})
      .then((r) => { if (alive) setEsCheck(r); })
      .catch((e) => { if (alive) setEsCheck({ ok: false, kind: "es", message: e instanceof Error ? e.message : String(e) }); });
    return () => { alive = false; };
  }, []);

  const readHeaders = async (picked: File) => {
    const request = ++headerRequest.current;
    setPreview(null);
    setOverrides({});
    if (picked.size > importLimitMB * 1024 * 1024) {
      setReading(false);
      setError(`文件超过 ${importLimitMB} MB，请拆分后重新选择`);
      return;
    }
    setReading(true);
    try {
      const head = await readImportHeaders(profile, picked);
      if (headerRequest.current !== request) return;
      setPreview(head);
      setOverrides(Object.fromEntries(head.mapping.rows.map((row) => [
        row.source, row.status === "ambiguous" ? "" : row.target,
      ])));
    } catch (err) {
      if (headerRequest.current !== request) return;
      setError(`无法读取表头，请检查文件后重新选择。${err instanceof Error ? err.message : String(err)}`);
    } finally {
      if (headerRequest.current === request) setReading(false);
    }
  };

  const mapping = preview?.mapping;
  const fieldLabel = (field: string) => mapping?.fieldLabels?.[field] ?? field;
  const claimed = new Set<string>();
  const duplicates = new Set<string>();
  for (const target of Object.values(overrides)) {
    if (!target) continue;
    if (claimed.has(target)) duplicates.add(target);
    claimed.add(target);
  }
  const missing = mapping?.required.filter((field) => !claimed.has(field)) ?? [];
  const problems = (preview?.check?.problems ?? []).filter((item) => item.kind !== "missing_required");
  const canImport = file && preview && !result && !reading && !saving && !busy &&
    !missing.length && !duplicates.size && !problems.some((item) => item.severity === "blocking");

  const submit = async () => {
    if (submitting.current || !canImport || !file) return;
    submitting.current = true;
    setBusy(true);
    setError("");
    setResult(null);
    try {
      const version = headerRequest.current;
      const done = await confirmAction({
        kind: "import", profile, revision: preview.revision, filename: preview.filename,
        sha256: preview.sha256, recreate, mapping: overrides,
      }, () => version === headerRequest.current, file);
      if (!done) return;
      const stats = { ...done, ok: true, filename: preview.filename } as DataImported;
      setResult(stats);
      if (stats.total === 0) {
        message.warning("导入完成，但一条记录都没读到 —— 检查表头是否与所选字段一致");
      } else if (stats.failed > 0) {
        message.warning(`导入完成，${stats.failed} 条失败`);
      } else {
        message.success(`已导入 ${stats.success} 条`);
      }
      onImported();
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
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
      title={`导入数据到 ${profile}`}
      open
      onCancel={busy ? undefined : onClose}
      closable={!busy}
      width={520}
      footer={[
        <Button key="cancel" disabled={busy} onClick={onClose}>
          关闭
        </Button>,
        <Button
          key="go"
          type="primary"
          loading={busy}
          disabled={!canImport}
          onClick={() => void submit()}
        >
          {busy ? "导入中…" : "开始导入"}
        </Button>,
      ]}
    >
      <p className="inspect-note">
        先核对表头映射。默认保留其他数据，相同记录会更新。导入后请核对成功、失败行数和转换提示。
      </p>
      {esCheck && !esCheck.ok && (
        <div className="import-check" role="alert">
          <div className="import-check-item blocking">
            <div className="import-check-msg">
              <span className="import-check-dot">✕</span>
              数据源（Elasticsearch）连不上，现在导入会失败。
            </div>
            <div className="import-check-fix">
              它是一台能按订单号/字段查询的数据库服务，档案的统计和报告都从这个地址取数。检查数据源地址（默认 http://127.0.0.1:9200）是否写对、ES 是否已启动，再回来重试。
              {esCheck.message ? <div>诊断：{esCheck.message}</div> : null}
            </div>
            {onOpenSettings && (
              <Button size="small" className="import-es-settings-btn" onClick={onOpenSettings}>去设置里检查数据源</Button>
            )}
          </div>
        </div>
      )}
      <Upload.Dragger
        accept=".xlsx,.xlsm,.xls,.csv"
        maxCount={1}
        fileList={fileList}
        beforeUpload={(picked) => {
          setFile(picked);
          setResult(null);
          setError("");
          setRecreate(false);
          void readHeaders(picked);
          return false; // 不自动上传，等用户点「开始导入」
        }}
        onRemove={() => {
          headerRequest.current++;
          setReading(false);
          setRecreate(false);
          setError("");
          setFile(null);
          setResult(null);
          setPreview(null);
          setOverrides({});
        }}
        disabled={busy}
      >
        <p className="ant-upload-drag-icon">
          <InboxOutlined />
        </p>
        <p className="ant-upload-text">点这里选 Excel / CSV，或拖进来</p>
        <p className="ant-upload-hint">单文件上限 {importLimitMB} MB，CSV 需 UTF-8 编码</p>
      </Upload.Dragger>

      <label className="import-recreate">
        <input
          type="checkbox"
          checked={recreate}
          disabled={busy}
          onChange={(e) => setRecreate(e.target.checked)}
        />
        <span>
          重建索引，整份替换现有数据
          <em>替换会影响共用此索引的所有档案。请先备份，确认没有其他写入。</em>
        </span>
      </label>
      {/* #52：原来只说「请先备份」却没有地方点。这里给一个真能点的「导出备份」：
          GET /api/profiles/{name}/backup → 索引里全部记录流成 JSONL 下载。 */}
      <div className="import-backup-row">
        <a
          className="import-backup-link"
          href={`/api/profiles/${encodeURIComponent(profile)}/backup`}
          download
          onClick={(e) => { if (busy) e.preventDefault(); }}
        >
          <DownloadOutlined /> 先导出一次备份（JSONL）
        </a>
        <span className="import-backup-hint">把当前索引里的全部记录下载到本机。重建前建议先点一次。</span>
      </div>

      {reading && <p className="import-note">正在读表头…</p>}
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
      {preview && (
        <div className="import-map">
          <div className="import-map-head">
            <span className="import-map-title">表头映射</span>
            <span className="import-map-hint">
              文件里的列名 → 档案字段。没对上的可以手动指，选「不使用」则不导入这一列。
            </span>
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
            <tbody>
              {preview.mapping.rows.map((row) => {
                const chosen = overrides[row.source] ?? "";
                const ambiguous = duplicates.has(chosen);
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
                        disabled={busy || !row.source.trim()}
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
                        <span className="import-map-badge ok">
                          {chosen !== row.target ? "手动指定" :
                            row.status === "exact" ? "同名" :
                            row.status === "alias" ? "别名" :
                            row.status === "normalized" ? "写法不同" : "手动指定"}
                        </span>
                      ) : (
                        <span className="import-map-badge dim">未对应</span>
                      )}
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
          <div className="import-map-save">
            <Button size="small" disabled={busy || saving || duplicates.size > 0} onClick={saveMapping}>
              {saving ? "保存中…" : "把这套映射存进档案"}
            </Button>
            <span className="import-map-hint">
              存了以后同名的列不用再指。只影响这个档案。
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

      {error && <div className="import-error">{error}</div>}

      {result && (
        <div className="import-result">
          <div>
            索引 <code>{result.index || "（未返回）"}</code>
          </div>
          <div>
            读到 <strong>{result.total}</strong> 条，成功 <strong>{result.success}</strong> 条
            {result.failed > 0 && <> ，失败 <strong>{result.failed}</strong> 条</>}
          </div>
          {result.recreated && <div className="import-note">索引已按勾选重建</div>}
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
    </Modal>
  );
}
