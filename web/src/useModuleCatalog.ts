import { useEffect, useState } from "react";
import { fetchModules } from "./api";
import type { ModuleSchema } from "./types";

export function useModuleCatalog(needed: boolean) {
  const [requested, setRequested] = useState(needed);
  const [attempt, setAttempt] = useState(0);
  const [status, setStatus] = useState<"loading" | "ready" | "error">("loading");
  const [modules, setModules] = useState<ModuleSchema[]>([]);
  useEffect(() => { if (needed) setRequested(true); }, [needed]);
  useEffect(() => {
    if (!requested) return;
    let alive = true;
    setStatus("loading");
    fetchModules().then(({ modules }) => {
      if (!alive) return;
      setModules(modules);
      setStatus("ready");
    }).catch(() => { if (alive) setStatus("error"); });
    return () => { alive = false; };
  }, [requested, attempt]);
  return { modules, status, preload: () => setRequested(true), retry: () => setAttempt(n => n + 1) };
}
