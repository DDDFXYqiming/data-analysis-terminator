import WorkbookArtifact from "./WorkbookArtifact";
import { useCallback, useEffect, useMemo, useState } from "react";
import { Alert, Button, Empty, Select, Spin, Tag, message } from "antd";
import {
  FileExcelOutlined,
  FileMarkdownOutlined,
  FileOutlined,
  FileTextOutlined,
} from "@ant-design/icons";
import { HintIcon } from "./HintIcon";
import {
  adoptHistoryReport,
  fetchHistoryFiles,
  fetchHistoryImportCandidates,
  fetchProfiles,
  fetchReportHistory,
  historyFileUrl,
  importHistoryReport,
} from "../api";
import type { components } from "../api-types.gen";
import type { HistoryEntry, HistoryFiles, HistoryImportCandidate } from "../api";

const FORMAT_LABEL: Record<string, string> = {
  markdown: "Markdown",
  html: "HTML",
  docx: "DOCX",
  ledger: "台账 XLSX",
};

/** #180：克制的文件类型图标（antd 线性图标，16px），辅助辨认文件名即可，不喧宾夺主。 */
function historyFileIcon(kind: string, name: string) {
  const ext = name.toLowerCase().split(".").pop() || "";
  if (kind === "ledger" || ext === "xlsx" || ext === "xls") return <FileExcelOutlined />;
  if (kind === "docx" || ext === "docx") return <FileTextOutlined />;
  if (kind === "markdown" || ext === "md") return <FileMarkdownOutlined />;
  if (kind === "html" || ext === "html" || ext === "htm") return <FileTextOutlined />;
  return <FileOutlined />;
}

function formatSize(n: number): string {
  if (n >= 1024 * 1024) return `${(n / 1024 / 1024).toFixed(1)} MB`;
  return `${(n / 1024).toFixed(1)} KB`;
}

/**
 * 从 `ApiError` 里取出后端给的 `detail`。
 *
 * `jsonFetch` 抛出来的是 `` `${status} ${statusText} ${原始body}` `` ——
 * 用来排查够了，但直接显示给用户会是一行
 * `409 Conflict {"detail":"outputs/ 里已经有同名目录: …"}`。
 * 这里只挑出那句人能读的；解析不出来就退回原消息。
 */
function humanError(e: unknown): string {
  const raw = String((e as any)?.message ?? e);
  const start = raw.indexOf('{"detail"');
  if (start >= 0) {
    try {
      const parsed = JSON.parse(raw.slice(start));
      const detail = parsed?.detail;
      if (typeof detail === "string" && detail) return detail;
      if (Array.isArray(detail) && detail[0]?.msg) return String(detail[0].msg);
    } catch {
      /* 不是完整 JSON（被截断了），走下面的兜底 */
    }
  }
  return raw;
}

type ReadingDraft = components["schemas"]["ReportReview"];
type ReadingSummary = components["schemas"]["ReadingSummary"];

export function HistoryReports({ profile, onContinue }: { profile?: string; onContinue: (draft: ReadingDraft) => void }) {
  const [entries, setEntries] = useState<HistoryEntry[] | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [drafts, setDrafts] = useState<ReadingSummary[]>([]);
  const [continuing, setContinuing] = useState("");
  const [continuationError, setContinuationError] = useState<{name: string; message: string}>();
  const [openName, setOpenName] = useState<string | null>(null);
  const [onlyMine, setOnlyMine] = useState(false);
  /** 正在给哪一份补归属（null = 没在补） */
  const [adopting, setAdopting] = useState<string | null>(null);
  const [importing, setImporting] = useState(false);
  const [profileOptions, setProfileOptions] = useState<string[]>([]);

  // 可选的归属只能来自**真实存在的 profile** —— 写一个不存在的名字，
  // 下次按 profile 筛选会看到「属于某个不存在的配置」的报告。
  useEffect(() => {
    fetchProfiles()
      .then((d) => setProfileOptions(d.profiles.map((p) => p.name)))
      .catch(() => setProfileOptions([]));
  }, []);

  const load = useCallback(() => {
    setEntries(null);
    setErr(null);
    fetch("/api/report-reviews")
      .then(r => r.ok ? r.json() : [])
      .then(setDrafts)
      .catch(() => setDrafts([]));
    fetchReportHistory()
      .then((d) => setEntries(d.entries))
      .catch((e: any) => setErr(String(e?.message || e)));
  }, []);

  useEffect(() => {
    load();
  }, [load]);

  async function continueFrom(entry: HistoryEntry) {
    setContinuing(entry.name);
    setContinuationError(undefined);
    try {
      const response = await fetch("/api/report-reviews/from-archive/" + encodeURIComponent(entry.name), { method: "POST" });
      if (!response.ok) {
        const error = await response.json().catch(() => ({}));
        throw new Error(typeof error.detail === "string" ? error.detail : "无法继续此归档，请重试");
      }
      onContinue(await response.json());
    } catch (error) {
      setContinuationError({ name: entry.name, message: error instanceof Error ? error.message : "无法继续此归档" });
    } finally {
      setContinuing("");
    }
  }

  const shown = useMemo(() => {
    const list = entries ?? [];
    // 不勾选时全部显示（含归属未知的）；勾选时只留当前 profile 的
    if (!onlyMine || !profile) return list;
    return list.filter((e) => e.profile === profile);
  }, [entries, onlyMine, profile]);

  if (err) {
    return (
      <Alert
        type="error"
        showIcon
        message={`读不到历史产物：${err}`}
        action={
          <Button size="small" onClick={load}>
            重试
          </Button>
        }
      />
    );
  }

  if (entries === null) {
    return (
      <div className="artifact-frame-loading">
        <Spin />
      </div>
    );
  }

  const unknown = entries.filter((e) => !e.profile).length;

  return (
    <div className="history-reports">
      <div className="artifact-subline">
        <span>共 {entries.length} 份</span>
        {unknown > 0 && <span>{unknown} 份未关联</span>}
        {profile && (
          <label className="history-filter">
            <input
              type="checkbox"
              checked={onlyMine}
              onChange={(e) => setOnlyMine(e.target.checked)}
            />
            只看当前配置（{profile}）
          </label>
        )}
        <Button size="small" onClick={load}>
          刷新
        </Button>
        <Button size="small" onClick={() => setImporting((v) => !v)}>
          {importing ? "取消导入" : "导入报告"}
        </Button>
      </div>

      {importing && (
        <ImportForm
          profiles={profileOptions}
          onDone={() => {
            setImporting(false);
            setOnlyMine(false);
            load();
          }}
          onCancel={() => setImporting(false)}
        />
      )}

      {shown.length === 0 ? (
        <Empty
          image={Empty.PRESENTED_IMAGE_SIMPLE}
          description={
            <div className="artifact-empty">
              {entries.length === 0 ? (
                "还没有历史报告。可以运行报告，或点击上方的「导入报告」。"
              ) : (
                <>
                  <div>没有属于 {profile} 的历史报告。</div>
                  <Button size="small" onClick={() => setOnlyMine(false)}>
                    查看全部 {entries.length} 份
                  </Button>
                </>
              )}
            </div>
          }
        />
      ) : (
        <ul className="history-list">
          {shown.map((entry) => (
            <li key={entry.name} className="history-item">
              <div className="history-head">
                <div className="history-title">
                  <b>{entry.title || entry.name}</b>
                  {entry.title && entry.title !== entry.name && (
                    <code className="history-dir">{entry.name}</code>
                  )}
                </div>
                <div className="history-badges">
                  {entry.formats.map((f) => (
                    <Tag key={f}>{FORMAT_LABEL[f] ?? f}</Tag>
                  ))}
                </div>
              </div>
              <div className="history-meta">
                <span>
                  归属：
                  {entry.profile ? (
                    <b>{entry.profile}</b>
                  ) : adopting === entry.name ? (
                    <AdoptForm
                      name={entry.name}
                      profiles={profileOptions}
                      onCancel={() => setAdopting(null)}
                      onDone={() => {
                        setAdopting(null);
                        load();
                      }}
                    />
                  ) : (
                    <>
                      <span className="history-unknown">未关联</span>
                      <HintIcon
                        text="可直接查看和下载。关联后可按配置筛选。"
                        placement="left"
                      />
                      {!entry.has_manifest && (
                        <Button
                          size="small"
                          type="link"
                          disabled={!profileOptions.length}
                          onClick={() => setAdopting(entry.name)}
                        >
                          关联配置
                        </Button>
                      )}
                    </>
                  )}
                </span>
                <span>
                  {entry.generated_at_source === "mtime" ? "生成时间未知 · 目录修改于 " : "报告生成于 "}
                  {String(entry.generated_at).replace("T", " ")}
                </span>
                <Button
                  size="small"
                  type="link"
                  onClick={() =>
                    setOpenName(openName === entry.name ? null : entry.name)
                  }
                >
                  {openName === entry.name ? "收起" : "查看文件"}
                </Button>
              </div>
              <div className="history-meta">
                <span>{entry.report_month ? "归档统计月 " + entry.report_month : "未记录正式统计月"}</span>
                {entry.continuation_file && entry.next_month
                  ? <>
                    <Button size="small" type="link" disabled={Boolean(continuing && continuing !== entry.name)}
                      loading={continuing === entry.name} onClick={() => void continueFrom(entry)}>
                      {drafts.some(draft => draft.archive?.name === entry.name) ? "继续 " : "续做 "}{entry.next_month} 报告
                    </Button>
                    <span>原件：{entry.continuation_file}</span>
                  </>
                  : <span>{entry.next_month ? "缺少唯一可核对原件，只能查看文件" : "仅供查看，不猜测报告期"}</span>}
              </div>
              {continuationError?.name === entry.name && <Alert type="warning" showIcon title={continuationError.message} />}
              {openName === entry.name && <HistoryFileList name={entry.name} />}
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}

function ImportForm({
  profiles,
  onDone,
  onCancel,
}: {
  profiles: string[];
  onDone: () => void;
  onCancel: () => void;
}) {
  const [source, setSource] = useState("");
  const [candidates, setCandidates] = useState<HistoryImportCandidate[] | null>(null);
  const [roots, setRoots] = useState<string[]>([]);
  const [manual, setManual] = useState(false);
  const [profile, setProfile] = useState<string | undefined>(undefined);
  const [title, setTitle] = useState("");
  const [rename, setRename] = useState(false);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);

  // #48：别让用户对着「服务器绝对路径」发呆 —— 先把 import/ 下能导的目录列出来直接选。
  useEffect(() => {
    let alive = true;
    fetchHistoryImportCandidates()
      .then((data) => {
        if (!alive) return;
        setCandidates(data.candidates);
        setRoots(data.roots);
      })
      .catch(() => {
        if (alive) setCandidates([]);
      });
    return () => { alive = false; };
  }, []);

  const submit = () => {
    setBusy(true);
    setErr(null);
    importHistoryReport({
      source: source.trim(),
      profile,
      title: profile ? title.trim() : "",
      on_conflict: rename ? "rename" : "reject",
    })
      .then((entry) => {
        message.success(`已导入：${entry.name}`);
        onDone();
      })
      .catch((e: any) => {
        setErr(humanError(e));
        setBusy(false);
      });
  };

  const options = (candidates ?? []).map((item) => ({
    value: item.path,
    label: `${item.name}${item.profile ? `（${item.profile}）` : ""}${item.title ? ` · ${item.title}` : ""}${item.formats?.length ? ` · ${item.formats.join("/")}` : ""}`,
  }));
  const loadingCandidates = candidates === null;

  return (
    <div className="history-import">
      <Alert
        type="info"
        showIcon
        message="导入的是磁盘上已有的产物目录"
        description={`从服务端 import/ 里已有的目录中选一个。只复制 markdown、html、docx 和 ledger 子目录，保留原件。${roots.length ? `允许的导入目录：${roots.join("、")}` : ""}`}
      />
      {!manual && (
        <label className="history-import-row">
          <span>选择报告目录</span>
          <Select
            size="small"
            style={{ minWidth: 320, maxWidth: 460 }}
            loading={loadingCandidates}
            value={source || undefined}
            onChange={(value) => { setSource(value); setErr(null); }}
            placeholder={loadingCandidates ? "正在查找可导入的目录…" : (options.length ? "选一个服务端 import/ 下的报告目录" : "import/ 下没有可导入的报告目录")}
            options={options}
            showSearch
            allowClear
            optionFilterProp="label"
          />
        </label>
      )}
      {manual && (
        <label className="history-import-row">
          <span>来源目录（绝对路径）</span>
          <input
            className="history-import-input"
            value={source}
            onChange={(e) => setSource(e.target.value)}
            /* 用表达式而不是字符串字面量：`` 在 JSX 属性里会被当成回车 */
            placeholder={"例如 D:\归档\report_20261126_143107"}
          />
        </label>
      )}
      <div className="history-import-row">
        <button
          type="button"
          className="history-import-toggle"
          onClick={() => { setManual((v) => !v); setSource(""); setErr(null); }}
        >
          {manual ? "← 回到目录选择" : "找不到？手动填写服务器绝对路径"}
        </button>
      </div>
      <label className="history-import-row">
        <span>归属方案（可不选）</span>
        <Select
          size="small"
          style={{ minWidth: 200 }}
          allowClear
          placeholder="留空表示归属未知"
          value={profile}
          onChange={setProfile}
          options={profiles.map((p) => ({ value: p, label: p }))}
          showSearch
        />
      </label>
      <label className="history-import-row">
        <span>标题（可留空）</span>
        <input
          className="history-import-input"
          value={title}
          disabled={!profile}
          placeholder={profile ? "" : "选定归属后可填写标题"}
          onChange={(e) => setTitle(e.target.value)}
        />
      </label>
      <label className="history-import-row">
        <span>同名时</span>
        <label className="history-filter">
          <input
            type="checkbox"
            checked={rename}
            onChange={(e) => setRename(e.target.checked)}
          />
          自动加 -2 后缀（不勾则拒绝）
        </label>
      </label>
      {err && <Alert type="error" showIcon message={err} />}
      <div className="history-import-actions">
        <Button
          size="small"
          type="primary"
          loading={busy}
          disabled={!source.trim()}
          onClick={submit}
        >
          导入
        </Button>
        <Button size="small" onClick={onCancel}>
          取消
        </Button>
      </div>
    </div>
  );
}

/**
 * 给一份归属未知的产物选 profile。
 *
 * **不预选任何值**。默认选中的那一项会被顺手点掉，而这里点错的后果是
 * 「这份报告属于别人」—— 用户之后按 profile 筛选就会把它当成自己的。
 * 宁可多点一下，也不默认。
 */
function AdoptForm({
  name,
  profiles,
  onCancel,
  onDone,
}: {
  name: string;
  profiles: string[];
  onCancel: () => void;
  onDone: () => void;
}) {
  const [picked, setPicked] = useState<string | undefined>(undefined);
  const [busy, setBusy] = useState(false);

  const submit = () => {
    if (!picked) return;
    setBusy(true);
    adoptHistoryReport(name, picked)
      .then(() => {
        message.success(`已登记归属：${picked}`);
        onDone();
      })
      .catch((e: any) => {
        // 409 是设计的一部分（已有归属不能改），不是意外
        message.error(humanError(e));
        setBusy(false);
      });
  };

  return (
    <span className="history-adopt">
      <Select
        size="small"
        style={{ minWidth: 180 }}
        placeholder="选择这份产物的 profile"
        value={picked}
        onChange={setPicked}
        options={profiles.map((p) => ({ value: p, label: p }))}
        showSearch
      />
      <Button size="small" type="primary" loading={busy} disabled={!picked} onClick={submit}>
        确定
      </Button>
      <Button size="small" onClick={onCancel}>
        取消
      </Button>
    </span>
  );
}

function HistoryFileList({ name }: { name: string }) {
  const [data, setData] = useState<HistoryFiles | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [preview, setPreview] = useState<string | null>(null);

  useEffect(() => {
    let alive = true;
    setData(null);
    setErr(null);
    fetchHistoryFiles(name)
      .then((d) => alive && setData(d))
      .catch((e: any) => alive && setErr(String(e?.message || e)));
    return () => {
      alive = false;
    };
  }, [name]);

  if (err) {
    return <Alert type="error" showIcon message={`读不到文件清单：${err}`} />;
  }
  if (!data) return <Spin />;
  if (!data.files.length) {
    return (
      <Empty
        image={Empty.PRESENTED_IMAGE_SIMPLE}
        description="这份产物里没有可展示的文件"
      />
    );
  }

  return (
    <div className="history-files">
      {/* #180：共用列轨道 —— 文件/大小/操作各占固定列，名字再长也不推走操作列。 */}
      <div className="history-file-row history-file-head" aria-hidden="true">
        <span className="history-file-col-name">文件</span>
        <span className="history-file-col-size">大小</span>
        <span className="history-file-col-act" />
      </div>
      {data.files.map((file) => {
        const workbook = file.name.toLowerCase().endsWith(".xlsx");
        const canPreview = workbook || file.format === "html" || file.format === "markdown";
        const kind = file.format || (workbook ? "ledger" : "");
        const open = preview === file.rel;
        return (
          <div key={file.rel} className="history-file">
            <div className={`history-file-row${open ? " is-open" : ""}`}>
              <span className="history-file-col-name">
                <span className={`history-file-icon history-file-icon-${kind || "file"}`} aria-hidden="true">
                  {historyFileIcon(kind, file.name)}
                </span>
                <span className="history-file-name" title={file.name}>{file.name}</span>
              </span>
              <span className="history-file-col-size history-file-size" title={`${file.size} 字节`}>
                {formatSize(file.size)}
              </span>
              <span className="history-file-col-act">
                {canPreview && (
                  <Button
                    size="small"
                    type="link"
                    aria-label={`${open ? "收起预览" : "预览"} ${file.name}`}
                    onClick={() =>
                      setPreview(open ? null : file.rel)
                    }
                  >
                    {open ? "收起预览" : "预览"}
                  </Button>
                )}
                <a
                  className="artifact-download"
                  href={historyFileUrl(name, file.rel)}
                  download={file.name}
                  aria-label={`下载 ${file.name}`}
                >
                  下载
                </a>
              </span>
            </div>
            {open && (
              <div className="history-file-preview">
                <div className="history-file-preview-head">
                  <span className="history-file-preview-name" title={file.name}>{file.name}</span>
                  <Button size="small" type="link" onClick={() => setPreview(null)}>收起预览</Button>
                </div>
                {workbook
                  ? <WorkbookArtifact key={file.rel} file={{ directory: name, path: file.rel }} />
                  : <HistoryPreview name={name} rel={file.rel} kind={file.format} />
                }
              </div>
            )}
          </div>
        );
      })}
    </div>
  );
}

/**
 * 预览一个历史文件。
 *
 * HTML 走 `fetch` + `srcDoc`（和「产物预览」里 `HtmlArtifact` 同一做法）：
 * 下载端点默认是 `attachment`，直接把 URL 给 iframe 会是空白框 ——
 * 接口 200、文件几十 KB 都看不出来，只有框里真的出现标题和表格才知道成了。
 *
 * Markdown 拉文本按等宽显示。历史产物没有对应的渲染器配置，
 * 硬套渲染反而会显示成和成品不一样的样子。
 */
function HistoryPreview({
  name,
  rel,
  kind,
}: {
  name: string;
  rel: string;
  kind: string;
}) {
  const [text, setText] = useState<string | null>(null);
  const [err, setErr] = useState<string | null>(null);

  useEffect(() => {
    let alive = true;
    setText(null);
    setErr(null);
    fetch(historyFileUrl(name, rel))
      .then((r) =>
        r.ok ? r.text() : Promise.reject(new Error(`HTTP ${r.status}`))
      )
      .then((t) => alive && setText(t))
      .catch((e: any) => alive && setErr(String(e?.message || e)));
    return () => {
      alive = false;
    };
  }, [name, rel]);

  if (err) return <Alert type="error" showIcon message={`读取失败：${err}`} />;
  if (text === null) return <Spin />;
  if (kind === "html") {
    return (
      <iframe
        className="history-frame"
        title={rel}
        srcDoc={text}
        sandbox="allow-scripts"
      />
    );
  }
  return <pre className="history-source">{text}</pre>;
}
