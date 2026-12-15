import { lazy, Suspense, useEffect, useMemo, useState } from "react";
import { Alert, Button, Empty, Spin, Tabs } from "antd";
import {
  ApiError,
  artifactKind,
  artifactUrl,
  fetchJob,
  fetchLatestReport,
} from "../api";
import type { LatestReport } from "../api";
import WorkbookArtifact from "./WorkbookArtifact";

const MarkdownArtifact = lazy(() => import("./MarkdownArtifact"));
const DocxArtifact = lazy(() => import("./DocxArtifact"));

type Props = {
  profile: string;
  jobId?: string | null;
  /** 打开时默认停在哪个 tab */
  defaultKind?: string;
  filename?: string;
  onHistory?: () => void;
};

const KIND_LABEL: Record<string, string> = {
  markdown: "Markdown",
  html: "HTML",
  docx: "DOCX",
  xlsx: "台账 XLSX",
  other: "其他",
};

/** tab 顺序按「最常看」排：HTML 成品第一，台账最后。 */
const KIND_ORDER = ["html", "markdown", "docx", "xlsx", "other"];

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
    // 后端只说了 stale，没说为什么。不猜原因。
    return { message: "这份成品可能不是最新的。重新运行报告可查看最新结果。" };
  }

  if (text.includes("产物文件已不在磁盘上") || text.includes("文件已不在")) {
    // 冒号后面是文件名，对用户有用（能知道缺的是哪个），留在 detail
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

  // 认不出来的原因：原样放 detail，主提示给通用说法。
  // 不把它塞进主提示 —— 那正是「内部诊断占主位」的问题。
  return {
    message: "这份成品可能不是最新的。重新运行报告可查看最新结果。",
    detail: text,
  };
}

export function ArtifactPreview({ profile, jobId, defaultKind, filename, onHistory }: Props) {
  const [loaded, setLoaded] = useState<LatestReport | null>(null);
  const [loading, setLoading] = useState(true);
  const [notRun, setNotRun] = useState(false);
  const [gone, setGone] = useState(false);
  const [err, setErr] = useState<string | null>(null);

  /*
   * 每次 profile / jobId 变化都重新取，旧请求的结果直接丢弃。
   * 快速切 profile 时上一个请求可能后回来，不设这个开关就会把旧成品
   * 显示在新 profile 的弹窗里 —— 正是“串号”最难查的那种。
   */
  useEffect(() => {
    let alive = true;
    setLoaded(null);
    setLoading(true);
    setNotRun(false);
    setGone(false);
    setErr(null);

    const request = jobId ? fetchJob(jobId) : fetchLatestReport(profile);
    request
      .then((job) => {
        if (!alive) return;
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
          if (!jobId) setNotRun(true);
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
    };
  }, [profile, jobId]);

  const groups = useMemo(
    () =>
      KIND_ORDER.map((kind) => ({
        kind,
        items: (loaded?.outputs ?? []).filter(
          (o) => artifactKind(o.name) === kind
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
              <div>本次服务启动后还没有可预览的成品</div>
              <div>以前生成的文件可以在历史报告中查看，也可以运行报告生成一份新成品。</div>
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

  // 只算一次：同一份原因翻三遍既费事，也可能前后不一致
  const staleInfo = describeStale(loaded.staleReason);

  const current =
    groups.find((g) => g.kind === effectiveActive)?.items ?? [];
  const pickedItem = current.find((o) => o.name === picked) ?? current[0];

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
      <div className="artifact-subline">
        <span className="artifact-saved">已保存的成品</span>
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
              key={o.name}
              type="button"
              className={
                "artifact-pick" + (o.name === pickedItem?.name ? " active" : "")
              }
              onClick={() => {
                setPicked(o.name);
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
              href={artifactUrl(loaded.id, pickedItem.name)}
              download={pickedItem.name}
            >
              下载
            </a>
          </div>
          {effectiveActive === "html" ? (
            <HtmlArtifact
              key={`${loaded.id}:${pickedItem.name}`}
              jobId={loaded.id}
              name={pickedItem.name}
            />
          ) : effectiveActive === "markdown" ? (
            <Suspense fallback={<Spin />}>
              <MarkdownArtifact
                key={`${loaded.id}:${pickedItem.name}`}
                jobId={loaded.id}
                name={pickedItem.name}
                source={mdSource}
              />
            </Suspense>
          ) : effectiveActive === "docx" ? (
            <Suspense fallback={<Spin />}>
              <DocxArtifact
                key={`${loaded.id}:${pickedItem.name}`}
                jobId={loaded.id}
                name={pickedItem.name}
              />
            </Suspense>
          ) : effectiveActive === "xlsx" ? (
            <WorkbookArtifact key={`${loaded.id}:${pickedItem.name}`}
              file={{ jobId: loaded.id, filename: pickedItem.name }} />
          ) : (
            <div className="artifact-binary">
              这类产物不能在浏览器里预览。
              <a
                href={artifactUrl(loaded.id, pickedItem.name)}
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
function HtmlArtifact({ jobId, name }: { jobId: string; name: string }) {
  const [html, setHtml] = useState<string | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [attempt, setAttempt] = useState(0);

  useEffect(() => {
    let alive = true;
    setHtml(null);
    setErr(null);
    fetch(artifactUrl(jobId, name))
      .then((r) => (r.ok ? r.text() : Promise.reject(new Error(`HTTP ${r.status}`))))
      .then((t) => alive && setHtml(t))
      .catch((e: any) => alive && setErr(String(e?.message || e)));
    return () => {
      alive = false;
    };
  }, [jobId, name, attempt]);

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
