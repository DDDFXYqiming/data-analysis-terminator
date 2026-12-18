import type { ArchiveSummary, DataImported } from "../api";
import "./ArchiveDetails.css";

export function ArchiveDetails({ summary, result }: {
  summary: ArchiveSummary;
  result: DataImported | null;
}) {
  const { files, entries, tables, full, partial, skipped, rows, baseline, updated } = summary;
  const groups = [
    { key: "partial", label: "部分对齐", count: partial },
    { key: "skipped", label: "跳过", count: skipped },
    { key: "full", label: "完全对齐", count: full },
  ];
  return (
    <section className="archive-details" aria-label="ZIP 合并清单">
      <div role="status">
        <strong>{result ? "导入结果" : "合并预检"}</strong>
        <span> · {entries} 个条目，识别 {tables} 张表，共 {rows} 行</span>
        {result && (
          <div>
            {result.added !== undefined
              ? <>新增 {result.added} 条、更新 {result.updated ?? 0} 条、跳过 {result.skipped ?? 0} 条</>
              : <>写入成功 {result.success} 行，失败 {result.failed} 行
                {Boolean(updated) && <span>（其中 {updated} 行更新了包内同一主键）</span>}</>}
          </div>
        )}
      </div>
      <div className="archive-baseline">按路径排序，基准表：{baseline}</div>
      {partial > 0 && <p>缺少的列留空，多出的列丢弃。若中英文列名指同一字段，请先核对别名。</p>}
      {groups.map(({ key, label, count }) => !count ? (
        <div key={key} className="archive-empty">{label} 0 个</div>
      ) : (
        <details key={key} className={key}>
          <summary>{label} {count} 个<span aria-hidden="true" /></summary>
          <ul>
            {files.filter(f => f.status === key).map((f, i) => (
              <li key={i}>
                <b>{f.name}</b>{f.rows !== undefined && <> · {f.rows} 行</>}
                {f.reason && <div>{f.reason}</div>}
                {!!f.missing?.length && <div>缺少（留空）：{f.missing.join("、")}</div>}
                {!!f.extra?.length && <div>多出（丢弃）：{f.extra.join("、")}</div>}
              </li>
            ))}
          </ul>
        </details>
      ))}
      {!result && <small>预检保留 10 分钟，关闭窗口后释放</small>}
    </section>
  );
}
