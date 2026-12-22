import { readImportHeaders, type HeaderPreview } from "./api";

const CHUNK = 4 * 1024 ** 2;
const STORAGE = "dat.import-upload.v1";
const capHeaders = (token?: string) => token ? { "X-DAT-Upload": token } : undefined;
const base = (profile: string) => `/api/profiles/${encodeURIComponent(profile)}/import/uploads`;
export type UploadProgress =
  | { phase: "fingerprint" } | { phase: "verify" } | { phase: "legacy" }
  | { phase: "upload"; received: number; total: number; resumed: number };
export type UploadPreview = HeaderPreview & { uploadToken?: string };
type Remembered = { token: string; expiresAt: number };
type Status = Remembered & { received: number; chunkBytes: number; complete: boolean };
class UploadError extends Error {
  constructor(readonly status: number, message: string) { super(message); }
}

function remembered(): Record<string, Remembered> {
  try {
    const saved = JSON.parse(localStorage.getItem(STORAGE) || "{}");
    return Object.fromEntries(Object.entries(saved as Record<string, Remembered>)
      .filter(([, v]) => typeof v?.token === "string" && v.expiresAt > Date.now() / 1000));
  } catch { return {}; }
}

function save(key: string, entry: Remembered) {
  try {
    const entries = { ...remembered(), [key]: { token: entry.token, expiresAt: entry.expiresAt } };
    localStorage.setItem(STORAGE, JSON.stringify(Object.fromEntries(
      Object.entries(entries).sort(([, a], [, b]) => b.expiresAt - a.expiresAt).slice(0, 16),
    )));
  } catch { /* Browser storage may be disabled; the current upload can still finish. */ }
}

export function clearImportUpload(profile: string, token?: string) {
  if (!token) return;
  try {
    const entries = Object.fromEntries(Object.entries(remembered()).filter(([, v]) => v.token !== token));
    localStorage.setItem(STORAGE, JSON.stringify(entries));
  } catch { /* The server also expires stalled uploads. */ }
  void fetch(base(profile), { method: "DELETE", headers: capHeaders(token), keepalive: true }).catch(() => undefined);
}

async function call<T>(url: string, init: RequestInit): Promise<T> {
  const res = await fetch(url, { ...init, cache: "no-store" });
  if (!res.ok) {
    const body = await res.json().catch(() => null);
    throw new UploadError(res.status, typeof body?.detail === "string" ? body.detail : "暂存文件未通过服务器核对");
  }
  return res.json() as Promise<T>;
}

async function digest(buffer: ArrayBuffer) {
  const hashed = await crypto.subtle.digest("SHA-256", buffer);
  return Array.from(new Uint8Array(hashed), b => b.toString(16).padStart(2, "0")).join("");
}

export async function stagedImportHeaders(profile: string, token: string, signal?: AbortSignal): Promise<UploadPreview> {
  const head = await call<HeaderPreview>(base(profile) + "/headers", {
    method: "POST", headers: capHeaders(token), signal,
  });
  return { ...head, uploadToken: token };
}

export function supportsResumableImport(file: File): boolean {
  return file.size > CHUNK && Boolean(globalThis.crypto?.subtle);
}

export async function uploadImportHeaders(
  profile: string, file: File, signal: AbortSignal, progress: (state: UploadProgress) => void,
): Promise<UploadPreview> {
  if (!supportsResumableImport(file)) {
    if (file.size > CHUNK) progress({ phase: "legacy" });
    return readImportHeaders(profile, file, signal);
  }
  progress({ phase: "fingerprint" });
  const parts: string[] = [];
  for (let offset = 0; offset < file.size; offset += CHUNK) {
    signal.throwIfAborted();
    parts.push(await digest(await file.slice(offset, offset + CHUNK).arrayBuffer()));
  }
  const manifest = JSON.stringify({ filename: file.name, size: file.size, parts });
  const key = profile + ":" + await digest(new TextEncoder().encode(manifest).buffer);
  const previous = remembered()[key];
  const url = base(profile);
  const begin = (token?: string) => call<Status>(url, {
    method: "POST", body: manifest, headers: { "Content-Type": "application/json", ...capHeaders(token) }, signal,
  });
  let status: Status;
  try {
    status = await begin(previous?.token);
  } catch (error) {
    if (!(error instanceof UploadError && error.status === 410 && previous)) throw error;
    status = await begin();
  }
  if (status.chunkBytes !== CHUNK || !Number.isInteger(status.received) ||
      status.received < 0 || status.received > parts.length) throw new Error("上传进度无法核对，请重新选择文件");
  save(key, status);
  const resumed = status.received;
  const update = () => progress({ phase: "upload", received: status.received, total: parts.length, resumed });
  update();
  for (let i = status.received; i < parts.length; i++) {
    signal.throwIfAborted();
    const next: Status = await call<Status>(url + `/parts/${i}`, {
      method: "PUT", body: file.slice(i * CHUNK, (i + 1) * CHUNK), headers: capHeaders(status.token), signal,
    });
    if (next.token !== status.token || next.received <= i ||
        next.received > parts.length || !Number.isInteger(next.received)) throw new Error("分片回执无法核对，请重新选择文件");
    status = next;
    save(key, status);
    update();
    i = status.received - 1;
  }
  progress({ phase: "verify" });
  const ready = await call<{ sha256: string }>(url + "/complete", {
    method: "POST", headers: capHeaders(status.token), signal,
  });
  const checked = await stagedImportHeaders(profile, status.token, signal);
  if (checked.sha256 !== ready.sha256) throw new Error("暂存文件与预检摘要不一致，请重新选择");
  return checked;
}
