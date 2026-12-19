import "./ArtifactPreview.css";
import { lazy, Suspense, useEffect, useMemo, useState } from "react";
import { Alert, Button, Empty, Spin, Tabs } from "antd";
import {
  ApiError,
  artifactKind,
  artifactUrl,
  fetchHistoryFiles,
  fetchJob,
  fetchLatestReport,
  fetchProfile,
  fetchReportHistory,
  fetchSelectedArchive, selectedArchiveFileURL,
  historyFileUrl,
  humanError,
} from "../api";
import type { ArchiveSelection, LatestReport, WorkbookFile } from "../api";
import { archiveKind, latestArchive } from "../artifacts/latestArchive";
import WorkbookArtifact from "./WorkbookArtifact";
import ReportFindingsNotice from "./ReportFindingsNotice";
import ReadingDeliveryChecks, {resolveArchiveDelivery, type DeliveryLocation} from "./ReadingDeliveryChecks";

const MarkdownArtifact = lazy(() => import("./MarkdownArtifact"));
const DocxArtifact = lazy(() => import("./DocxArtifact"));

type Props = {
  profile: string;
  selection?: ArchiveSelection;
  jobId?: string | null;
  defaultKind?: string;
  filename?: string;
  onHistory?: () => void;
  onClose?: () => void;
  onModelSettings?: () => void;
  onRerun?: () => void;
  onLocateDelivery?:(value:DeliveryLocation)=>void;
  hasUnsavedDraft?: boolean;
};

const KIND_LABEL: Record<string, string> = {
  markdown: "Markdown",
  html: "HTML",
  docx: "DOCX",
  xlsx: "台账 XLSX",
  other: "其他",
};

const KIND_ORDER = ["html", "markdown", "docx", "xlsx", "other"];

type PreviewItem = { key: string; name: string; size: number; kind: string; url: string; file: WorkbookFile };
type PreviewReport = Omit<LatestReport, "outputs"> & { outputs: PreviewItem[]; exactArchive?: ArchiveSelection };

function jobPreview(job: LatestReport): PreviewReport {
  return {
    ...job,
    outputs: job.outputs.map(item => ({
      ...item, key: item.name, kind: artifactKind(item.name), url: artifactUrl(job.id, item.name),
      file: { jobId: job.id, filename: item.name },
    })),
  };
}

async function latestPreview(profile: string): Promise<PreviewReport> {
  const history = await fetchReportHistory(profile).catch(error => {
    throw new Error("读取历史归档失败：" + humanError(error));
  });
  const candidate = latestArchive(history.entries, profile);
  if (!candidate) return jobPreview(await fetchLatestReport(profile));

  const { entry, finishedAt } = candidate;
  const listing = await fetchHistoryFiles(entry.name).catch(error => {
    throw new Error("读不到最近归档的文件清单：" + humanError(error));
  });
  if (listing.name !== entry.name) throw new Error("最近归档的文件清单不匹配");
  const outputs = listing.files.flatMap(item => {
    const kind = archiveKind(item);
    if (!kind) return [];
    return [{
      key: item.rel, name: item.name, size: item.size, kind, url: historyFileUrl(entry.name, item.rel),
      file: { directory: entry.name, path: item.rel },
    }];
  });
  if (!outputs.length) throw new Error("最近归档没有可读取的成品文件，请在历史报告中核对");
  return { id: entry.name, profile, finishedAt, stale: false, staleReason: null, outputs, findingReview: listing.findingReview };
}

function formatSize(n: number): string {
  if (n >= 1024 * 1024) return `${(n / 1024 / 1024).toFixed(1)} MB`;
  return `${(n / 1024).toFixed(1)} KB`;
}

function formatTime(ts: number | null): string {
  if (!ts) return "时间未知";
  return new Date(ts * 1000).toLocaleString("zh-CN", { hour12: false });
}

function describeStale(reason: string | null | undefined): {
  message: string;
  detail?: string;
} {
  const text = (reason || "").trim();

  if (!text) {
    return { message: "这份成品可能不是最新的。重新运行报告可查看最新结果。" };
  }

  if (text.includes("产物文件已不在磁盘上") || text.includes("文件已不在")) {
    const files = text.split(/[:：]/).slice(1).join("：").trim();
    return {
      message: "这份成品有文件已经不在磁盘上，可能看不全。重新运行可生成完整版本。",
      detail: files || undefined,
    };
  }

  if (text.includes("配置改过") || text.includes("配置已修改")) {
    return {
      message: "报告配置已修改，当前显示的是上次生成的版本。重新运行可查看最新结果。",
    };
  }

  return {
    message: "这份成品可能不是最新的。重新运行报告可查看最新结果。",
    detail: text,
  };
}

export function ArtifactPreview({ profile, selection, jobId, defaultKind, filename, onHistory, onClose, onLocateDelivery, hasUnsavedDraft, onModelSettings, onRerun }: Props) {
  const [loaded, setLoaded] = useState<PreviewReport | null>(null);
  const [loading, setLoading] = useState(true);
  const [notRun, setNotRun] = useState(false);
  const [gone, setGone] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const [delivery, setDelivery] = useState<{profile:string;draft:string}>();
  const [attempt,setAttempt]=useState(0);

  useEffect(() => {
    let alive = true;
    const controller = new AbortController();
    setDelivery(undefined);
    setLoaded(null);
    setLoading(true);
    setNotRun(false);
    setGone(false);
    setErr(null);

    const request = selection ? fetchSelectedArchive(selection, controller.signal).then(exact => {
      if (exact.profile !== profile || exact.archive !== selection.archive || exact.version !== selection.version ||
          exact.filename !== selection.filename || exact.format !== selection.format) {
        throw new Error("成品或版本与所选项不符，请从历史报告重新核对");
      }
      return { id: exact.archive, profile, finishedAt: Date.parse(exact.generatedAt) / 1000,
        stale: false, staleReason: null, exactArchive: exact, findingReview: exact.findingReview,
        outputs: [{ key: exact.filename, name: exact.filename, size: exact.size, kind: exact.format,
          url: selectedArchiveFileURL(exact), file: { selection: exact } }],
      };
    }) : jobId ? fetchJob(jobId).then(jobPreview) : (async()=>{
      // A selected task keeps its historical path; only the current/latest
      // entry resolves whether this is an archived-period formal report.
      let draft:string|null;
      try{draft=await resolveArchiveDelivery(await fetchProfile(profile),profile,controller.signal);}
      catch(e){throw new Error("未能核对当前方案的归档关系：" + humanError(e));}
      if(draft){
        if(alive)setDelivery({profile,draft});
        return null;
      }
      if(!alive)return null;
      return latestPreview(profile);
    })();
    request
      .then((job) => {
        if (!alive || !job) return;
        if (job.profile !== profile) {
          setErr(
            "报告与当前配置不匹配，请重新打开预览"
          );
          return;
        }
        setLoaded(job);
      })
      .catch((e: any) => {
        if (!alive) return;
        if (e instanceof ApiError && e.status === 404) {
          if (!jobId && !selection) setNotRun(true);
          else setGone(true);
          return;
        }
        setErr(String(e?.message || e));
      })
      .finally(() => {
        if (alive) setLoading(false);
      });

    return () => {
      alive = false;
      controller.abort();
    };
  }, [profile, selection, jobId, attempt]);

  const groups = useMemo(
    () =>
      KIND_ORDER.map((kind) => ({
        kind,
        items: (loaded?.outputs ?? []).filter(
          (o) => o.kind === kind
        ),
      })).filter((g) => g.items.length > 0),
    [loaded]
  );

  const [active, setActive] = useState<string>(() => filename ? artifactKind(filename) : defaultKind ?? "html");
  const [picked, setPicked] = useState(filename ?? "");
  const [mdSource, setMdSource] = useState(false);

  const effectiveActive = groups.some((g) => g.kind === active)
    ? active
    : (groups[0]?.kind ?? "html");

  useEffect(() => {
    setActive(filename ? artifactKind(filename) : defaultKind ?? "html");
    setPicked(filename ?? "");
    setMdSource(false);
  }, [profile, jobId, filename, defaultKind]);

  if (!jobId && delivery?.profile===profile) {
    if(hasUnsavedDraft)return <Alert type="warning" showIcon title="先保存编辑，再查看本期正式成品"
      description="未保存改动不会被合入上一版。可单独从历史报告查看原件。" />;
    return <ReadingDeliveryChecks key={delivery.draft} draft={delivery.draft} expectedProfile={profile}
      onLocate={onLocateDelivery} close={onClose??onHistory??(()=>{})} closeLabel="返回编辑器" />;
  }
  if (loading) {
    return (
      <div className="artifact-preview artifact-loading">
        <Spin />
      </div>
    );
  }

  if (notRun) {
    return (
      <div className="artifact-preview">
        <Empty
          image={Empty.PRESENTED_IMAGE_SIMPLE}
          description={
            <div className="artifact-empty">
              <div>该方案还没有可预览的成品</div>
              <div>可在历史报告中查看未关联的文件，或运行报告生成一份新成品。</div>
              {onHistory && <Button onClick={onHistory}>打开历史报告</Button>}
            </div>
          }
        />
      </div>
    );
  }

  if (gone) {
    return (
      <div className="artifact-preview">
        <Alert
          type="warning"
          showIcon
          message="这次运行的记录已经不在了"
          description="服务重启后任务列表会清空。请重新运行报告，再打开新的成品。"
        />
      </div>
    );
  }

  if (err || !loaded) {
    return (
      <div className="artifact-preview">
        <Alert
          type="error"
          showIcon
          message="读不到产物信息"
          description={err || "后端没有返回可用的任务"}
          action={<Button onClick={()=>setAttempt(n=>n+1)}>重新读取</Button>}
        />
      </div>
    );
  }

  if (loaded.outputs.length === 0) {
    return (
      <div className="artifact-preview">
        <Empty
          image={Empty.PRESENTED_IMAGE_SIMPLE}
          description="这次运行没有产物，先检查 report.yaml 的 outputs 再跑一次。"
        />
      </div>
    );
  }

  const staleInfo = describeStale(loaded.staleReason);

  const current =
    groups.find((g) => g.kind === effectiveActive)?.items ?? [];
  const pickedItem = current.find((o) => o.key === picked) ?? current[0];

  return (
    <div className="artifact-preview">
      {loaded.stale && (
        <Alert
          type="warning"
          showIcon
          className="artifact-note"
          message="这份成品可能过期"
          description={
            <div>
              <div>{staleInfo.message}</div>
              {staleInfo.detail && (
                <div className="artifact-stale-detail">{staleInfo.detail}</div>
              )}
            </div>
          }
        />
      )}
      <ReportFindingsNotice review={loaded.findingReview} onModelSettings={onModelSettings} onRerun={onRerun} />
      <div className="artifact-subline">
        <span className="artifact-saved">{loaded.exactArchive?.title || "已保存的成品"}</span>
        {loaded.exactArchive && <span>归档 {loaded.exactArchive.archive}{loaded.exactArchive.month ? ` · ${loaded.exactArchive.month}` : ""}</span>}
        <span>生成于 {formatTime(loaded.finishedAt)}</span>
        <span>共 {loaded.outputs.length} 个文件</span>
      </div>
      <Tabs
        size="small"
        activeKey={effectiveActive}
        onChange={kind => {
          setActive(kind);
          setPicked(kind === (filename && artifactKind(filename)) ? filename ?? "" : "");
          setMdSource(false);
        }}
        items={groups.map((g) => ({
          key: g.kind,
          label: `${KIND_LABEL[g.kind] ?? g.kind} (${g.items.length})`,
        }))}
      />
      {current.length > 1 && (
        <div className="artifact-picker">
          {current.map((o) => (
            <button
              key={o.key}
              type="button"
              className={
                "artifact-pick" + (o.key === pickedItem?.key ? " active" : "")
              }
              onClick={() => {
                setPicked(o.key);
                setMdSource(false);
              }}
            >
              {o.name}
            </button>
          ))}
        </div>
      )}
      {pickedItem ? (
        <div className="artifact-body">
          <div className="artifact-meta">
            <span className="artifact-name">{pickedItem.name}</span>
            <span className="artifact-size">{formatSize(pickedItem.size)}</span>
            {effectiveActive === "markdown" && (
              <span className="artifact-view-switch">
                <button
                  type="button"
                  className={mdSource ? "" : "active"}
                  onClick={() => setMdSource(false)}
                >
                  渲染
                </button>
                <button
                  type="button"
                  className={mdSource ? "active" : ""}
                  onClick={() => setMdSource(true)}
                >
                  源码
                </button>
              </span>
            )}
            <a
              className="artifact-download"
              href={pickedItem.url}
              download={pickedItem.name}
            >
              下载
            </a>
          </div>
          {effectiveActive === "html" ? (
            <HtmlArtifact key={pickedItem.url} url={pickedItem.url} name={pickedItem.name} />
          ) : effectiveActive === "markdown" ? (
            <Suspense fallback={<Spin />}>
              <MarkdownArtifact key={pickedItem.url} sourceUrl={pickedItem.url} source={mdSource} />
            </Suspense>
          ) : effectiveActive === "docx" ? (
            <Suspense fallback={<Spin />}>
              <DocxArtifact key={pickedItem.url} sourceUrl={pickedItem.url} />
            </Suspense>
          ) : effectiveActive === "xlsx" ? (
            <WorkbookArtifact key={pickedItem.url} file={pickedItem.file} />
          ) : (
            <div className="artifact-binary">
              这类产物不能在浏览器里预览。
              <a
                href={pickedItem.url}
                download={pickedItem.name}
              >
                下载后用对应软件打开
              </a>
            </div>
          )}
        </div>
      ) : (
        <Spin />
      )}
    </div>
  );
}

/**
 * HTML 成品：先取回附件正文，再以 srcDoc 塞进沙箱 iframe。
 *
 * 下载端点默认 `Content-Disposition: attachment`，直接把 URL 给 iframe
 * 会得到一个空白框 —— 所以这里自己 fetch 文本，附件头不影响预览。
 *
 * `allow-scripts` 让 pyecharts 的图表脚本能跑；**不给** `allow-same-origin`，
 * iframe 拿到不透明源，拿不到本应用的 cookie / storage / 父页面 DOM。
 */
function HtmlArtifact({ url, name }: { url: string; name: string }) {
  const [html, setHtml] = useState<string | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [attempt, setAttempt] = useState(0);

  useEffect(() => {
    let alive = true;
    setHtml(null);
    setErr(null);
    fetch(url)
      .then((r) => (r.ok ? r.text() : Promise.reject(new Error(`HTTP ${r.status}`))))
      .then((t) => alive && setHtml(t))
      .catch((e: any) => alive && setErr(String(e?.message || e)));
    return () => {
      alive = false;
    };
  }, [url, attempt]);

  if (err) {
    return (
      <Alert
        type="error"
        showIcon
        message={`HTML 读取失败：${err}`}
        action={
          <Button size="small" onClick={() => setAttempt((n) => n + 1)}>
            重试
          </Button>
        }
      />
    );
  }
  if (html === null) {
    return (
      <div className="artifact-frame-loading">
        <Spin />
      </div>
    );
  }
  return (
    <iframe
      className="artifact-frame"
      title={name}
      srcDoc={html}
      sandbox="allow-scripts"
      referrerPolicy="no-referrer"
    />
  );
}
