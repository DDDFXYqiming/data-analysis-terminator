export const API_BASE = process.env.PI_SIDECAR_API || "http://127.0.0.1:8010";

export function profileReader(profileRef) {
  const pending = new Map();
  return (path) => {
    const { signal } = profileRef;
    if (!signal) throw new Error("本轮对话已结束");
    signal.throwIfAborted();
    const same = pending.get(path);
    if (same?.signal === signal) return same.promise;
    const promise = apiGet(path, signal).finally(() => {
      if (pending.get(path)?.promise === promise) pending.delete(path);
    });
    pending.set(path, { signal, promise });
    return promise;
  };
}

async function apiGet(path, signal) {
  const res = await fetch(API_BASE + path, { signal });
  if (!res.ok) throw new Error(`${path} -> ${res.status}`);
  return res.json();
}

export async function apiPost(path, body, signal) {
  const res = await fetch(API_BASE + path, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body ?? {}),
    signal,
  });
  if (!res.ok) {
    let detail = "";
    try {
      const data = await res.json();
      detail = data?.detail ?? data?.message ?? "";
    } catch {
    }
    throw new Error(`${path} -> ${res.status}${detail ? ` ${detail}` : ""}`);
  }
  return res.json();
}
