"use client";

import { useCallback, useEffect, useRef, useState } from "react";

/**
 * Load data on mount / when `deps` change, with an optional polling interval.
 * Pass `enabled=false` to skip (e.g. when the user lacks the role for an endpoint).
 */
export function useApi<T>(
  loader: (signal: AbortSignal) => Promise<T>,
  deps: unknown[],
  opts: { enabled?: boolean; pollMs?: number | false } = {},
) {
  const { enabled = true, pollMs = false } = opts;
  const [data, setData] = useState<T | undefined>(undefined);
  const [error, setError] = useState<Error | null>(null);
  const [loading, setLoading] = useState(enabled);
  const loaderRef = useRef(loader);
  loaderRef.current = loader;
  const ctrl = useRef<AbortController | null>(null);

  const reload = useCallback(async (quiet = false) => {
    ctrl.current?.abort();
    const c = new AbortController();
    ctrl.current = c;
    if (!quiet) setLoading(true);
    try {
      const d = await loaderRef.current(c.signal);
      if (!c.signal.aborted) { setData(d); setError(null); }
    } catch (e) {
      if ((e as Error).name !== "AbortError" && !c.signal.aborted) setError(e as Error);
    } finally {
      if (!c.signal.aborted) setLoading(false);
    }
  }, []);

  useEffect(() => {
    if (!enabled) { setLoading(false); setData(undefined); return; }
    setData(undefined);
    reload();
    return () => ctrl.current?.abort();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [enabled, ...deps]);

  useEffect(() => {
    if (!enabled || !pollMs) return;
    const h = setInterval(() => { if (document.visibilityState === "visible") reload(true); }, pollMs);
    return () => clearInterval(h);
  }, [enabled, pollMs, reload]);

  return { data, error, loading, reload, setData };
}
