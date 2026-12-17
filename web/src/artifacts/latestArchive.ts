import type { HistoryEntry, HistoryFiles } from "../api";

const isoDateTime = /^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:\d{2})?$/;
const kinds = { html: "html", markdown: "markdown", docx: "docx", ledger: "xlsx" } as const;
type Kind = (typeof kinds)[keyof typeof kinds];

// A manually associated/imported directory can report its mtime as an estimate,
// not as the time a run of this configuration successfully saved a report.
export function latestArchive(entries: HistoryEntry[], profile: string) {
  let latest: {entry: HistoryEntry; finishedAt: number} | undefined;
  for (const entry of entries) {
    if (!profile || entry.profile !== profile || !entry.has_manifest || entry.generated_at_source !== "manifest" ||
        !isoDateTime.test(entry.generated_at) || !Object.values(entry.file_counts).some(n => n > 0)) continue;
    const finishedAt = Date.parse(entry.generated_at) / 1000;
    if (!Number.isFinite(finishedAt)) continue;
    if (!latest || finishedAt > latest.finishedAt ||
        (finishedAt === latest.finishedAt && entry.name > latest.entry.name)) latest = {entry, finishedAt};
  }
  return latest;
}

export function archiveKind(file: HistoryFiles["files"][number]): Kind | undefined {
  if (file.size <= 0) return;
  const ext = file.name.split(".").pop()?.toLowerCase() ?? "";
  switch (file.format) {
    case "html": return ["html","htm"].includes(ext) ? kinds.html : undefined;
    case "markdown": return ["md","markdown"].includes(ext) ? kinds.markdown : undefined;
    case "docx": return ext === "docx" ? kinds.docx : undefined;
    case "ledger": return ext === "xlsx" ? kinds.ledger : undefined;
  }
}
