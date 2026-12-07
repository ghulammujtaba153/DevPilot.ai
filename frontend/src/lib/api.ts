// Thin client for the DevPilot API. All calls go to /api/*, which Next.js proxies to FastAPI.

const TOKEN_KEY = "devpilot_token";

export function getToken(): string | null {
  if (typeof window === "undefined") return null;
  return window.sessionStorage.getItem(TOKEN_KEY);
}
export function setToken(token: string | null) {
  if (token) window.sessionStorage.setItem(TOKEN_KEY, token);
  else window.sessionStorage.removeItem(TOKEN_KEY);
}

export class ApiError extends Error {
  constructor(message: string, public status: number) { super(message); }
}

type Query = Record<string, string | number | boolean | null | undefined | (string | number)[]>;

export function withQuery(path: string, query?: Query): string {
  if (!query) return path;
  const p = new URLSearchParams();
  for (const [k, v] of Object.entries(query)) {
    if (v === undefined || v === null || v === "") continue;
    if (Array.isArray(v)) v.forEach((x) => p.append(k, String(x)));
    else p.append(k, String(v));
  }
  const s = p.toString();
  return s ? `${path}?${s}` : path;
}

export async function api<T = unknown>(
  method: string, path: string, body?: unknown, opts: { auth?: boolean; signal?: AbortSignal } = {},
): Promise<T> {
  const headers: Record<string, string> = { accept: "application/json" };
  if (body !== undefined) headers["content-type"] = "application/json";
  const token = getToken();
  if (opts.auth !== false && token) headers.authorization = `Bearer ${token}`;
  let r: Response;
  try {
    r = await fetch(`/api${path}`, {
      method, headers, body: body === undefined ? undefined : JSON.stringify(body), signal: opts.signal, cache: "no-store",
    });
  } catch (e) {
    if ((e as Error).name === "AbortError") throw e;
    throw new ApiError("Cannot reach the DevPilot API. Is the backend running?", 0);
  }
  if (r.status === 204) return null as T;
  const data = await r.json().catch(() => ({}));
  if (!r.ok) {
    const d = (data as { detail?: unknown }).detail;
    let msg = r.statusText || `HTTP ${r.status}`;
    if (typeof d === "string") msg = d;
    else if (Array.isArray(d)) msg = d.map((e: { msg?: string }) => e.msg).filter(Boolean).join("; ");
    else if (r.status >= 500 && r.status !== 502 && r.status !== 503) msg = "The DevPilot API returned an error. Is the backend running?";
    throw new ApiError(msg, r.status);
  }
  return data as T;
}

export const get = <T,>(path: string, query?: Query, opts?: { auth?: boolean; signal?: AbortSignal }) =>
  api<T>("GET", withQuery(path, query), undefined, opts);
export const post = <T,>(path: string, body?: unknown) => api<T>("POST", path, body);
export const put = <T,>(path: string, body?: unknown) => api<T>("PUT", path, body);
export const del = (path: string) => api<null>("DELETE", path);
