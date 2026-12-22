import { useEffect, useState } from "react";
import { Alert, Button } from "antd";
import { humanError, openTerminologyReview, recheckTerminology, type ChapterTerminology } from "../api";

type TextFormat = "markdown" | "html" | "docx";

export default function HistoryTerminologyChecks({ archive, profile, format, filename }: {
  archive: string; profile: string; format: TextFormat; filename: string;
}) {
  const [data, setData] = useState<{ url: string; checks: ChapterTerminology[] }>();
  const [changed, setChanged] = useState<Record<string, ChapterTerminology>>({});
  const [busy, setBusy] = useState("");
  const [error, setError] = useState("");
  useEffect(() => {
    const controller = new AbortController();
    void openTerminologyReview(profile, archive, format, filename, controller.signal)
      .then(result => { if (!controller.signal.aborted) setData(result); })
      .catch(() => {}); // Old files have no review receipt; the file remains usable.
    return () => controller.abort();
  }, [archive, filename, format, profile]);

  if (!data?.checks.length) return null;
  const retry = async (metric: string) => {
    setError("");
    setBusy(metric);
    try {
      const item = await recheckTerminology(data.url, metric);
      setChanged(prior => ({ ...prior, [metric]: item }));
    } catch (reason) {
      setError(humanError(reason));
    } finally {
      setBusy("");
    }
  };
  return <section aria-label="章节术语核对">
    <h4>章节术语核对</h4>
    <p>只检查词面，不判断报告的推断。补核最多处理 20 个候选和 20 次原文查询，不重跑模型或改写旧成品。</p>
    {error && <Alert type="warning" message={error} />}
    <ul>{data.checks.map(original => {
      const updated = changed[original.metric];
      const result = updated ?? original;
      const a = result.audit;
      return <li key={result.metric}>
        <strong>{result.chapter || result.metric}</strong> · {updated ? "补核结果" : "生成时结果"}
        <p>候选 {a.candidate_total} · 候选截断 {a.truncated_terms} · 标签命中 {a.tag_checked} · 原文已查 {a.raw_checked} ·
          预算未查 {a.skipped_terms} · 查询失败 {a.query_errors} · 无匹配 {a.no_match_terms} ·
          {a.manual_review ? "待人工核对" : "词面核对完成"}</p>
        {result.canRecheck && <Button size="small" loading={busy === result.metric}
          disabled={!!busy && busy !== result.metric} onClick={() => void retry(result.metric)}>仅补核本段</Button>}
        {!result.canRecheck && (a.truncated_terms + a.skipped_terms + a.query_errors > 0) &&
          <p>暂无相同数据版本的可用补核依据；请人工核对</p>}
        {updated && <p>归档成品和生成时核验记录保持不变</p>}
      </li>;
    })}</ul>
  </section>;
}
