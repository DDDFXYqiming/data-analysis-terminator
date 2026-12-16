export async function readBackup(response: Response) {
  if (!response.ok) {
    const error = await response.json().catch(() => null);
    throw new Error(typeof error?.detail === "string" ? error.detail : "备份失败，请检查数据源后重试。");
  }
  const count = response.headers.get("X-Backup-Records");
  const type = response.headers.get("Content-Type")?.split(";")[0].trim();
  if (type !== "application/x-ndjson" || !count || !/^\d+$/.test(count)) {
    throw new Error("无法确认备份格式或记录数，请检查报告服务版本。");
  }
  const file = await response.blob();
  const length = response.headers.get("Content-Length");
  const mismatch = length !== null && !response.headers.has("Content-Encoding") && file.size !== Number(length);
  if (mismatch || (file.size === 0) !== (count === "0")) {
    throw new Error("备份文件不完整，请重新导出。");
  }
  const encoded = /filename\*=UTF-8''([^;]+)/i.exec(response.headers.get("Content-Disposition") ?? "");
  return { file, count, filename: encoded ? decodeURIComponent(encoded[1]) : "backup.jsonl" };
}
