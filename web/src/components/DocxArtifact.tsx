import { useEffect, useRef, useState } from "react";
import { Alert, Button, Spin, Tooltip } from "antd";
import { QuestionCircleOutlined } from "@ant-design/icons";
import { artifactUrl } from "../api";

/**
 * DOCX 成品：本地懒加载 docx-preview，把 Word 文件按自身版式渲染出来。
 *
 * 浏览器没有 Word 的分页引擎，字体和纸张也未必一致，所以这里只做近似预览；
 * 分页差异在界面上明说，最终以 Word 打开为准。
 */
export default function DocxArtifact({
  jobId,
  name,
  sourceUrl,
}: {
  jobId?: string;
  name?: string;
  sourceUrl?: string;
}) {
  const bodyRef = useRef<HTMLDivElement>(null);
  const stage = useRef<HTMLDivElement>(null);
  const [pages, setPages] = useState<HTMLElement[]>([]);
  const [page, setPage] = useState(0);
  const [zoom, setZoom] = useState("fit");
  useEffect(() => {
    const viewport = stage.current;
    if (!viewport || !pages.length) return;
    const update = () => {
      const top = viewport.getBoundingClientRect().top + viewport.clientHeight * 0.4;
      const index = pages.findIndex(node => node.getBoundingClientRect().bottom > top);
      setPage(index < 0 ? pages.length-1 : index);
    };
    const size = () => {
      const width = Math.max(...pages.map(node => node.offsetWidth), 1);
      const scale = zoom === "fit" ? Math.min(1, (viewport.clientWidth-36)/width) : Number(zoom);
      viewport.style.setProperty("--page-scale", String(Math.max(0.1, scale)));
      update();
    };
    const observer = new ResizeObserver(size);
    observer.observe(viewport);
    size();
    viewport.addEventListener("scroll", update);
    return () => {
      observer.disconnect();
      viewport.removeEventListener("scroll", update);
    };
  }, [pages, zoom]);
  const [loading, setLoading] = useState(true);
  const [err, setErr] = useState<string | null>(null);
  const [attempt, setAttempt] = useState(0);

  useEffect(() => {
    let alive = true;
    let mount: HTMLDivElement | null = null;

    const run = async () => {
      const el = bodyRef.current;
      if (!el) {
        setLoading(false);
        return;
      }
      setLoading(true);
      setPages([]);
      setErr(null);
      el.innerHTML = "";
      /*
       * 每次渲染放进自己的 mount，而不是直接写 body。
       * 快速切文件时旧的一次 renderAsync 可能还没结束，它会写进已经被
       * 摘掉的节点，不会把新文件盖回旧内容。
       */
      mount = document.createElement("div");
      mount.className = "artifact-docx-mount";
      el.appendChild(mount);
      const target = mount;
      try {
        const res = await fetch(sourceUrl ?? artifactUrl(jobId ?? "", name ?? ""));
        if (!res.ok) {
          const detail = await res.json().catch(() => null);
          throw new Error(typeof detail?.detail === "string" ? detail.detail : `HTTP ${res.status}`);
        }
        const blob = await res.blob();
        const { renderAsync } = await import("docx-preview");
        if (!alive) return;
        await renderAsync(blob, target, undefined, {
          className: "artifact-docx-page",
          inWrapper: true,
          breakPages: true,
          ignoreLastRenderedPageBreak: true,
          useBase64URL: true,
          // altChunk 允许把原始 HTML 塞进文档，预览不执行它
          renderAltChunks: false,
        });
        if (alive) setPages(Array.from(target.querySelectorAll<HTMLElement>("section.artifact-docx-page")));
      } catch (e: any) {
        if (alive) setErr(String(e?.message || e));
      } finally {
        if (alive) setLoading(false);
      }
    };

    run();
    return () => {
      alive = false;
      mount?.remove();
    };
  }, [jobId, name, attempt, sourceUrl]);

  return (
    <div className="artifact-docx">
      <div className="document-controls">
        <label>缩放 <select aria-label="文档缩放" value={zoom} onChange={e=>setZoom(e.target.value)}>
          <option value="fit">适应宽度</option>
          <option value="0.75">75%</option><option value="1">100%</option>
          <option value="1.25">125%</option><option value="1.5">150%</option>
        </select></label>
        {pages.length > 1 && <>
          <Button size="small" disabled={!page} onClick={()=>pages[page-1]?.scrollIntoView({block:"start"})}>上一页</Button>
          <span>{page+1} / {pages.length}</span>
          <Button size="small" disabled={page+1>=pages.length} onClick={()=>pages[page+1]?.scrollIntoView({block:"start"})}>下一页</Button>
        </>}
        <Tooltip trigger={["hover","focus","click"]} title="浏览器使用本机字体近似排版，分页和行距可能与 Word 不同，最终以 Word 为准。">
          <Button size="small" type="text" aria-label="文档排版说明" icon={<QuestionCircleOutlined/>}/>
        </Tooltip>
      </div>
      {err && (
        <Alert
          type="error"
          showIcon
          message={`DOCX 渲染失败：${err}`}
          action={
            <Button size="small" onClick={() => setAttempt((n) => n + 1)}>
              重试
            </Button>
          }
        />
      )}
      <div className="artifact-docx-stage" ref={stage} tabIndex={0}>
        {loading && (
          <div className="artifact-docx-loading">
            <Spin />
          </div>
        )}
        <div ref={bodyRef} className="artifact-docx-body" />
      </div>
    </div>
  );
}
