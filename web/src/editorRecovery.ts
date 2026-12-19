import { useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import type { useEditorStructure } from "./useEditorStructure";
import type { Ledger, MetricRevisionReceipt } from "./api";
import type { FieldDraft } from "./components/FieldsTab";

export type Changes = { body?: ReturnType<typeof useEditorStructure>["bodyDraft"]; ledgers?: Ledger[]; fields?: FieldDraft[] };
export type RecoveryDraft = { at: number; base: string; changes: Changes };
type RecordState = { token: string; content: string; revision: string };
type Cache = { sending?: string; token: string; previous: string; copy: RecoveryDraft | null };
type State = "loading" | "ready" | "pending" | "saved" | "failed" | "conflict";
const key = (profile: string) => "dat.edit.v1:" + profile;
const random = () => Array.from(crypto.getRandomValues(new Uint8Array(16)), n => n.toString(16).padStart(2, "0")).join("");
const empty = (): Cache => ({ token: "", previous: "", copy: null });
function cached(profile: string): Cache {
  return JSON.parse(localStorage.getItem(key(profile)) || "null") ?? empty();
}
export function hasRecovery(profile: string) {
  try { return Boolean(cached(profile).copy); } catch { return false; }
}
function remember(profile: string, value: Cache) {
  localStorage.setItem(key(profile), JSON.stringify(value));
}
async function request(profile: string, value?: Cache): Promise<RecordState> {
  const id = "dat.edit.owner";
  if (!localStorage.getItem(id)) localStorage.setItem(id, random() + random());
  const res = await fetch("/api/editor-recovery/" + encodeURIComponent(profile), {
    method: value ? "PUT" : "GET",
    headers: { "Content-Type": "application/json", "X-Draft-Key": localStorage.getItem(id)! },
    body: value && JSON.stringify({ previous: value.previous, token: value.token, content: value.copy ? JSON.stringify(value.copy) : "" }),
    signal: AbortSignal.timeout(12000),
  });
  if (!res.ok) throw new Error(String(res.status));
  return res.json();
}
function locked<T>(name: string, task: () => Promise<T>) {
  return navigator.locks ? navigator.locks.request(name, task) : task();
}
async function upload(profile: string) {
  return locked(key(profile), async () => {
    const value = cached(profile);
    if (value.token === value.previous) return;
    remember(profile, { ...value, sending: value.token });
    await request(profile, value);
    const latest = cached(profile);
    if (latest.previous === value.previous) remember(profile, { ...latest, sending: undefined, previous: value.token });
  });
}
/** Park a reviewed copy under a newly created profile without writing its formal configuration. */
export async function parkRecoveredCopy(profile: string, draft: RecoveryDraft, revision: string) {
  await locked(key(profile), async () => {
    const remote = await request(profile);
    const old = cached(profile);
    if (remote.revision !== revision || remote.content || remote.token || old.copy || old.token)
      throw new Error("新副本已变化，未覆盖其中的草稿");
    remember(profile, { token: random(), previous: "", copy: { ...draft, base: revision, at: Date.now() } });
  });
  // If the server is temporarily unavailable, the new copy still has a durable
  // local draft and the editor's usual recovery flow can retry the same token.
  void upload(profile).catch(() => {});
}

export function matchesMetricWrite(
  session: { base: string; token: string },
  draft: Pick<Cache, "copy" | "token">,
  receipt: MetricRevisionReceipt | null,
  readback: string,
): receipt is MetricRevisionReceipt {
  return !!receipt && draft.token === session.token && receipt.before === session.base
    && receipt.after === readback && (!draft.copy || draft.copy.base === session.base);
}

export function useRecovery(profile: string, changes: Changes, busy: boolean) {
  const [state, status] = useState<State>("loading");
  const [offered, offer] = useState<RecoveryDraft | null>(null);
  const [active, activate] = useState(false);
  const [at, stamp] = useState(0);
  const [attempt, retry] = useState(0);
  const [lastSaved, saved] = useState("");
  const current = useRef({ profile: "", token: "", revision: "", base: "", ready: false, conflicted: false });
  const data = useMemo(() => JSON.stringify(changes, function (k, v) {
    return k === "data" && this.type && this.config ? null : v;
  }),
    [changes.body, changes.ledgers, changes.fields]);
  const dirty = data !== "{}";
  const previous = useRef("");
  const conflict = () => {
    current.current.conflicted = true;
    status("conflict");
  };
  const report = (error: unknown) => {
    if (error instanceof Error && error.message === "409") conflict();
    else if (!current.current.conflicted) status("failed");
  };
  useLayoutEffect(() => {
    const session = { profile, token: "", revision: "", base: "", ready: false, conflicted: false };
    current.current = session;
    offer(null);
    activate(false);
    stamp(0);
    previous.current = "";
    status("loading");
    if (!profile) return;
    let live = true;
    const changed = (e: StorageEvent) => {
      if (e.key === key(profile) && cached(profile).token !== session.token) conflict();
    };
    window.addEventListener("storage", changed);
    void locked(key(profile), async () => {
      const remote = await request(profile);
      if (!live) return;
      let value = cached(profile);
      if (value.copy && !remote.token && value.previous) {
        value = { ...value, previous: "", sending: undefined };
        remember(profile, value);
      } else if (value.sending && value.sending === remote.token && value.token !== remote.token) {
        value = { ...value, previous: remote.token, sending: undefined };
        remember(profile, value);
      } else if (value.token === value.previous || value.token === remote.token) {
        value = { previous: remote.token, token: remote.token, copy: remote.content ? JSON.parse(remote.content) : null };
        remember(profile, value);
      } else if (value.previous !== remote.token) throw new Error("409");
      session.token = value.token;
      session.revision = remote.revision;
      session.base = value.copy?.base || remote.revision;
      session.ready = true;
      saved(localStorage.getItem(key(profile) + ":saved") ?? "");
      offer(value.copy);
      if (!session.conflicted) status(value.token === value.previous ? "ready" : "pending");
    }).catch(error => { if (live) report(error); });
    return () => {
      live = false;
      window.removeEventListener("storage", changed);
      if (session.ready) void upload(profile).catch(() => {});
    };
  }, [profile, attempt]);

  function write(copy: RecoveryDraft | null) {
    const session = current.current;
    try {
      const old = cached(profile);
      if (!session.ready || session.profile !== profile || session.conflicted || session.token !== old.token) throw new Error("409");
      const token = random();
      remember(profile, { token, copy, previous: old.previous, sending: old.sending });
      session.token = token;
      stamp(copy?.at ?? 0);
      status("pending");
      return true;
    } catch (error) { report(error); return false; }
  }
  useLayoutEffect(() => {
    if (!profile || !current.current.ready || busy || offered || state === "conflict") return;
    if (!dirty && !active) return;
    if (previous.current === data) return;
    const copy = dirty ? { at: Date.now(), base: current.current.base, changes: JSON.parse(data) } : null;
    if (write(copy)) {
      previous.current = data;
      activate(dirty);
    }
  }, [profile, data, busy, offered, active, state]);

  useEffect(() => {
    if (state !== "pending") return;
    let live = true;
    const flush = () => {
      void upload(profile).then(() => {
        if (live && !current.current.conflicted && cached(profile).token === cached(profile).previous) status("saved");
      }).catch(error => { if (live) report(error); });
    };
    const timer = setTimeout(flush, dirty ? 850 : 0);
    const hidden = () => { if (document.hidden) flush(); };
    document.addEventListener("visibilitychange", hidden);
    return () => { live = false; clearTimeout(timer); document.removeEventListener("visibilitychange", hidden); };
  }, [profile, state, at, dirty, data]);

  function park() {
    let copy;
    try { copy = cached(profile).copy; } catch (error) { report(error); return false; }
    if (!copy || current.current.conflicted || previous.current !== data) return false;
    offer(copy);
    activate(false);
    previous.current = "";
    void upload(profile).catch(() => {});
    return true;
  }
  function download() {
    const blob = new Blob([JSON.stringify(offered?.changes ?? JSON.parse(data), null, 2)], { type: "application/json" });
    const link = document.createElement("a");
    link.href = URL.createObjectURL(blob);
    link.download = profile + "-草稿.json";
    link.click();
    setTimeout(() => URL.revokeObjectURL(link.href), 1000);
  }
  function discard() {
    if (!write(null)) return false;
    current.current.base = current.current.revision;
    offer(null);
    activate(false);
    previous.current = "";
    return true;
  }
  function resume() {
    offer(null);
    previous.current = "";
  }
  async function commit(task: (checkpoint: (part: keyof Changes) => Promise<void>, latestRevision: () => string) => Promise<boolean>) {
    return locked("dat.save:" + profile, async () => {
      const session = current.current;
      try {
        const remote = await request(profile);
        if (!session.ready || session !== current.current || session.conflicted || session.base !== remote.revision ||
            cached(profile).token !== session.token || offered) throw new Error("409");
        const remaining: Changes = JSON.parse(data);
        return await task(async part => {
          const next = await request(profile);
          session.base = session.revision = next.revision;
          delete remaining[part];
          const now = new Date().toLocaleString();
          saved(now);
          localStorage.setItem(key(profile) + ":saved", now);
          if (!write(Object.keys(remaining).length ? { at: Date.now(), base: session.base, changes: remaining } : null))
            throw new Error("409");
          previous.current = JSON.stringify(remaining);
          activate(Object.keys(remaining).length > 0);
          void upload(profile).catch(() => {});
        }, () => session.base);
      } catch (error) { if (session === current.current) report(error); return false; }
    });
  }
  function advanceMetricRevision(receipt: MetricRevisionReceipt | null, readback: string) {
    const session = current.current;
    if (session.profile !== profile) return false;
    try {
      const savedDraft = cached(profile);
      if (!session.ready || session.conflicted || offered
          || !matchesMetricWrite(session, savedDraft, receipt, readback)) throw new Error("409");
      // Only this audited metrics write can move the base. Preserve edits and
      // rotate their token, including when the preceding upload is still pending.
      if (savedDraft.copy && receipt.before !== receipt.after
          && !write({ ...savedDraft.copy, base: receipt.after, at: Date.now() })) {
        conflict();
        return false;
      }
      session.base = session.revision = receipt.after;
      return true;
    } catch (error) { report(error); return false; }
  }

  return {
    state, offered, at, lastSaved, resume, park, discard, commit, download,
    hasRecoveryDraft: !!offered || dirty,
    draftForReview: () => offered ?? (dirty ? {
      at, base: current.current.base, changes: JSON.parse(data) as Changes,
    } : null),
    advanceMetricRevision,
    stale: !!offered && offered.base !== current.current.revision,
    safe: !!profile && current.current.ready && (!dirty || previous.current === data) && state !== "conflict",
    retry: () => {
      if (!current.current.ready) retry(n => n + 1);
      else { previous.current = ""; status("pending"); }
    },
    savedRevision: () => current.current.ready && current.current.profile === profile ? current.current.revision : "",
    refreshBase: async () => {
      const session = current.current;
      const base = session.base;
      const remote = await request(profile);
      if (session === current.current && session.base === base && !session.conflicted) {
        const stored = cached(profile);
        if (!stored.copy && stored.token === session.token) session.base = session.revision = remote.revision;
      }
    },
  };
}
